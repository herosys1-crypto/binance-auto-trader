"""🏦 Fix 595 — 서브계정에서 「새 전략 (기존 방식)」 수동 관리: 예약 진입 계정 · 화면 계정 선택."""
from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest
from sqlalchemy.orm import sessionmaker

JS = Path(__file__).resolve().parents[2] / "app" / "static" / "js"


@pytest.fixture
def sched(db_session, make_user, make_exchange_account, make_strategy, monkeypatch):
    """예약 워커를 진짜 DB 로 돌린다 — 거래소·주문·신호만 가짜."""
    from datetime import datetime, timedelta, timezone
    import app.core.api_backoff as AB
    import app.core.crypto as CR
    import app.integrations.binance.client as BCM
    import app.services.execution_service as ES
    import app.services.position_limit as PL
    import app.services.stage_entry_signal as SES
    from app.models.system_setting import SystemSetting
    from app.workers import scheduled_entry_worker as W
    u = make_user()
    main = make_exchange_account(user=u, api_key_enc="MAIN", is_testnet=False)
    sub = make_exchange_account(user=u, api_key_enc="SUB", is_testnet=False)
    db_session.add(SystemSetting(key=W.ENABLED_KEY, value="1"))
    db_session.commit()
    orders, banned = [], set()

    def make(acc, status="WAITING", mode=W.SCHEDULED_MARKER):
        x = make_strategy(user=u, exchange_account=acc, symbol_str="SCHUSDT", side="SHORT", status=status)
        x.capital_management_mode, x.created_at = mode, datetime.now(timezone.utc) - timedelta(hours=1)
        db_session.commit()
        return x.id

    class Exec:
        def __init__(self, db, **k):
            self.k = k["api_key"]

        def start_stage1(self, sid, **kw):
            orders.append((self.k, sid))
    monkeypatch.setattr(W, "SessionLocal", sessionmaker(bind=db_session.get_bind()))
    monkeypatch.setattr(W, "_redis", lambda: None)
    monkeypatch.setattr(AB, "is_account_banned", lambda i: i in banned)
    monkeypatch.setattr(CR, "decrypt_text", lambda x: x)
    monkeypatch.setattr(BCM, "BinanceClient", lambda **k: object())
    monkeypatch.setattr(PL, "check_position_slot", lambda db, w: (True, "", 0, 9))
    monkeypatch.setattr(SES, "check_stage_entry_signal", lambda *a, **k: (True, "ok", {}))
    monkeypatch.setattr(ES, "ExecutionService", Exec)
    return SimpleNamespace(db=db_session, main=main, sub=sub, make=make, orders=orders, banned=banned, run=W.run_scheduled_entry_once)


def test_scheduled_order_uses_the_strategys_own_account(sched):
    sid = sched.make(sched.sub)
    sched.run()
    assert sched.orders == [("SUB", sid)]


def test_scheduled_main_account_unchanged(sched):
    sid = sched.make(sched.main)
    sched.run()
    assert sched.orders == [("MAIN", sid)]


def test_scheduled_duplicate_is_per_account(sched):
    sched.make(sched.main, status="STAGE1_OPEN", mode="fixed")
    sid = sched.make(sched.sub)
    sched.run()
    assert sched.orders == [("SUB", sid)]
    sched.orders.clear()
    sched.make(sched.sub, status="STAGE1_OPEN", mode="fixed")
    assert sched.run()["skipped"] == {"already_active": 1} and sched.orders == []


@pytest.mark.parametrize("why", ["inactive", "banned"])
def test_scheduled_sub_unavailable_never_falls_back_to_main(sched, why):
    sched.make(sched.sub)
    if why == "inactive":
        sched.sub.is_active = False
        sched.db.commit()
    else:
        sched.banned.add(sched.sub.id)
    sched.run()
    assert sched.orders == []


NODE = shutil.which("node")
HARNESS = r"""
const fs=require('fs'),vm=require('vm');
const radios=[1,5,7].map(v=>({value:String(v),checked:false})), el={};
const mk=id=>(el[id]=el[id]||{id,style:{},checked:false,textContent:'',classList:{toggle(){},add(){}}});
const log={toast:[],bal:0,submit:0};
const ctx={console,Date,Object,String,Number,Math,JSON,
 cmState:{accountId:null,preview:null,editingStrategyId:null,_triggerMode:'PRICE_DOWN_PCT'},
 document:{getElementById:mk,querySelectorAll:()=>radios,querySelector:q=>{const m=q.match(/value="([^"]*)"/);const r=radios.find(x=>x.value===m[1]);
   return r?new Proxy(r,{set(t,k,v){if(k==='checked'&&v)radios.forEach(x=>x.checked=false);t[k]=v;return true}}):null}},
 toast:m=>log.toast.push(m),updateCmSubmit:()=>log.submit++,loadBalanceForPreview:()=>log.bal++,escapeHtml:s=>String(s).replace(/</g,'&lt;'),
 api:async p=>p.includes('copy/targets')?{enabled:true,targets:[{account_id:5,ratio:'0.5'}]}:ACC};
const ACC=[{id:5,is_primary:false,is_testnet:false,label:'<b>둘째'},{id:1,is_primary:true,is_testnet:false,label:null},{id:7,is_primary:false,is_testnet:false}];
vm.createContext(ctx);
for(const f of ['cm-account.js','cm-ladder.js']) vm.runInContext(fs.readFileSync(process.argv[2]+'/'+f,'utf8'),ctx);
const run=s=>vm.runInContext(s,ctx), tick=()=>new Promise(r=>setTimeout(r,5)), out={};
(async()=>{
 ctx.ACC=ACC;
 run("showLadderExtras(true,true)"); await tick();
 out.noPrimary=run("pickDefaultAccount([{id:5,is_primary:false}])");
 out.def=run("rememberAccounts(ACC); pickDefaultAccount(ACC).id"); run("setCmAccount(1)"); await tick();
 const wrap=mk('cm-copy-subs-wrap'), box=mk('cm-copy-subs');
 out.mainWrap=wrap.style.display; box.checked=true; out.wantMain=run("wantCopySubs()");
 run("setCmAccount(5)"); await tick();
 out.subWrap=wrap.style.display; out.subBox=box.checked; out.subRadio=radios.find(r=>r.checked).value;
 run("lockCmAccount(7)"); out.editFollows=ctx.cmState.accountId;
 out.locked=radios.map(r=>!!r.disabled); run("lockCmAccount(99)"); out.allLocked=radios.every(r=>r.disabled); out.editMissing=ctx.cmState.accountId; out.toasts=log.toast.length; out.anyChecked=radios.some(r=>r.checked);
 ctx.cmState.preview={}; ctx.cmState._duplicateActive=true; run("setCmAccount(1)"); await tick();
 out.bal=log.bal; out.dup=ctx.cmState._duplicateActive; out.backWrap=wrap.style.display;
 out.badgeMain=run("accountBadgeHtml(1)"); out.badgeSub=run("accountBadgeHtml(5)"); out.text=[1,5,7,42].map(i=>run(`accountText(${i})`));
 console.log(JSON.stringify(out));
})();
"""


@pytest.mark.skipif(NODE is None, reason="node 없음")
def test_account_choice_behaviour(tmp_path):
    h = tmp_path / "h.js"
    h.write_text(HARNESS, encoding="utf-8")
    r = subprocess.run([NODE, str(h), str(JS)], capture_output=True, text=True, encoding="utf-8", timeout=30)
    assert r.returncode == 0, r.stderr
    o = json.loads(r.stdout)
    assert o["noPrimary"] is None                                   # 주 계정을 못 쓰면 아무것도 안 고른다
    assert o["locked"] == [True, True, False] and o["allLocked"] is True   # 수정 = 원래 계정만
    assert o["def"] == 1                                            # 목록 순서와 무관하게 주 계정이 기본
    assert o["mainWrap"] == "flex" and o["wantMain"] is True
    assert o["subWrap"] == "none" and o["subBox"] is False and o["subRadio"] == "5"
    assert o["editFollows"] == 7 and o["editMissing"] is None and o["toasts"] == 1 and o["anyChecked"] is False
    assert o["bal"] == 1 and o["dup"] is False and o["backWrap"] == "flex"
    assert o["badgeMain"] == "" and "서브계정 #5" in o["badgeSub"] and "<b>" not in o["badgeSub"]
    assert o["text"] == ["주 계정 #1", "서브계정 #5 (<b>둘째)", "서브계정 #7", "계정 #42"]


def test_screen_wiring():
    html = (JS.parent / "index.html").read_text(encoding="utf-8")
    assert 0 < html.index("cm-account.js") < html.index("cm-loaders.js?")
    read = lambda n: (JS / n).read_text(encoding="utf-8")  # noqa: E731
    assert "setCmAccount(_def595 ? _def595.id : null)" in read("cm-loaders.js") and "accountText(a.id)" in read("cm-loaders.js")
    prev, om, ld = read("cm-prev-blueprint.js"), read("cm-open-modal.js"), read("cm-loaders.js")
    assert "accountId" not in prev and "exchange_account_id" not in prev       # 불러온 전략은 계정을 못 바꾼다
    assert "_lockedAccountId: editStrategyId ? (_orig369.exchange_account_id ?? null) : undefined" in om
    assert om.index("let _orig369 = null;") < om.index("if (editStrategyId) {")     # 블록 밖 선언 — 안에 두면 수정 창이 ReferenceError 로 안 열린다
    assert ld.index("_lockedAccountId !== undefined) lockCmAccount") < ld.index("else setCmAccount(")
    assert "accountText(cmState.accountId)" in read("cm-submit.js") and "accountText(cmState.accountId)" in read("multi-symbol.js")
    assert "accountBadgeHtml(s.exchange_account_id)" in read("strategies-list.js")
