"""In-game WebView pages for the gacha screen (zh-TW / ja-JP).

The client opens these pages itself; the server only decides what they show:

/web/gacha/detail/<id>  ガチャ詳細 dialog, 提供内容 tab: rates and pool size
/web/news/show/         ガチャ詳細 tab of archived banners (no id is sent)
/web/gacha/commercial   特定商取引法の表示 button, first tab: the gacha filter
/web/tos/fund           same dialog, second tab: current filter and how-to

The filter page saves through GET /web/gacha/filter/apply (APPLY_PATH).  The
WebView's own fetch() carries no login token, so the page embeds a signed,
short-lived token naming its save (gacha_filter.issue_token).  The client only
re-reads the gacha list when the gacha scene is rebuilt, so the page tells the
player to leave ガチャ and come back after closing the dialog.
"""

import html
import json
import re

import gacha_filter as gf
import gacha_lib
import savedata_lib as sd

APPLY_PATH = "/web/gacha/filter/apply"
LANG_KEY = "festibattle.dashboard.lang"  # shared with the dashboard page

TEXT = {
    "zh-TW": {
        "lang.switch": "日本語",
        "lang.switchLabel": "切換成日文",
        "detail.title": "卡池詳細",
        "detail.unknown": "卡池 #{id}",
        "detail.period": "期間 {start} ～ {end}",
        "detail.since": "初出 {start}（結束日未記錄）",
        "detail.estimated": "結束日依原始票券期限推定。",
        "rates.title": "官方提供割合（單抽）",
        "rates.rarity": "稀有度",
        "rates.rate": "割合",
        "rates.contents": "內容",
        "rates.r5": "戰鬥服（Pickup 各 0.4%）",
        "rates.r4": "飾品",
        "rates.r3": "飾品 10% ＋ 徽章 20%",
        "rates.r2": "徽章",
        "rates.source": "來源：遊戲內官方告示（AppMedia 轉錄）。一般池不含合作物品；"
                        "合作池限自身系列；復刻池限當時已釋出的物品；NPC 角色不入池。",
        "pool.summary": "本池 ★5 陣容 {n5} 件（合計 {sum5}%）・★4 {n4} 件・★3 {n3} 件・★2 {n2} 件。",
        "news.body": "這是封存的卡池。提供割合與陣容請看「提供内容」分頁。",
        "hint.filter": "想篩選扭蛋一覽，請按扭蛋頁左下的「特定商取引法の表示」。",
        "filter.title": "扭蛋篩選",
        "filter.save": "存檔：{label}",
        "filter.now": "目前顯示 {shown} / {total} 個卡池。",
        "filter.query": "搜尋（名稱・說明）",
        "filter.query.ph": "初音未來 / 白貓 / 復刻",
        "filter.group": "系列",
        "filter.all": "全部",
        "filter.yearFrom": "開始年份",
        "filter.yearTo": "結束年份",
        "filter.hideRevival": "隱藏復刻（略過重複的卡池）",
        "filter.apply": "套用",
        "filter.reset": "顯示全部",
        "filter.applying": "套用中…",
        "filter.applied": "已套用：顯示 {shown} / {total} 個卡池。",
        "filter.fallback": "條件命中 0 個，已改為顯示全部，避免遊戲卡住。",
        "filter.refresh": "按「とじる」關閉後，切到其他畫面（例如ホーム）再回到ガチャ，扭蛋一覽就會更新。",
        "filter.zero": "條件命中 0 個時會顯示全部卡池，避免遊戲卡住。",
        "filter.needLogin": "請先在標題畫面登入，才能設定扭蛋篩選。",
        "err.expired": "這個頁面已過期，請關閉後重新開啟。",
        "err.cross_site": "請求來源不符，已拒絕。",
        "err.no_save": "找不到這個存檔，請回到標題畫面重新登入。",
        "err.network": "無法連到伺服器，請稍後再試。",
        "err.unknown": "套用失敗。",
        "guide.title": "篩選說明",
        "guide.current": "目前條件",
        "guide.query": "搜尋",
        "guide.group": "系列",
        "guide.years": "年份",
        "guide.hideRevival": "隱藏復刻",
        "guide.any": "不限",
        "guide.yes": "是",
        "guide.no": "否",
        "guide.yearRange": "{from} ～ {to}",
        "guide.howTo": "使用方式",
        "guide.step1": "在「特定商取引法の表示」分頁設定條件，按「套用」。",
        "guide.step2": "按「とじる」關閉這個視窗。",
        "guide.step3": "切到其他畫面（例如ホーム）再回到ガチャ，扭蛋一覽就會更新。",
        "guide.dashboard": "電腦上的儀表板「扭蛋篩選」分頁也能設定，每個存檔各自一份。",
    },
    "ja-JP": {
        "lang.switch": "中文",
        "lang.switchLabel": "中国語（繁体字）に切り替え",
        "detail.title": "ガチャ詳細",
        "detail.unknown": "ガチャ #{id}",
        "detail.period": "期間 {start}〜{end}",
        "detail.since": "初出 {start}（終了日不明）",
        "detail.estimated": "終了日は当時のチケット期限から推定しています。",
        "rates.title": "提供割合（単発）",
        "rates.rarity": "レアリティ",
        "rates.rate": "割合",
        "rates.contents": "内容",
        "rates.r5": "バトルウェア（ピックアップ各 0.4%）",
        "rates.r4": "アクセサリー",
        "rates.r3": "アクセサリー 10%＋バッジ 20%",
        "rates.r2": "バッジ",
        "rates.source": "出典：ゲーム内の公式告知（AppMedia 転載）。通常ガチャにコラボアイテムは含まれず、"
                        "コラボガチャは自シリーズのみ、復刻ガチャは当時実装済みのアイテムのみ。NPC キャラは対象外。",
        "pool.summary": "このガチャの ★5 は {n5} 種（合計 {sum5}%）・★4 {n4} 種・★3 {n3} 種・★2 {n2} 種。",
        "news.body": "アーカイブのガチャです。提供割合とラインナップは「提供内容」タブをご覧ください。",
        "hint.filter": "ガチャ一覧の絞り込みは、ガチャ画面左下の「特定商取引法の表示」から行えます。",
        "filter.title": "ガチャ絞り込み",
        "filter.save": "セーブ：{label}",
        "filter.now": "現在 {shown} / {total} 件を表示中。",
        "filter.query": "検索（名前・説明）",
        "filter.query.ph": "初音ミク / 白猫 / 復刻",
        "filter.group": "シリーズ",
        "filter.all": "すべて",
        "filter.yearFrom": "開始年",
        "filter.yearTo": "終了年",
        "filter.hideRevival": "復刻を非表示（重複するガチャを省く）",
        "filter.apply": "適用",
        "filter.reset": "すべて表示",
        "filter.applying": "適用中…",
        "filter.applied": "適用しました：{shown} / {total} 件を表示。",
        "filter.fallback": "一致が 0 件のため、ゲームが止まらないよう全件表示にしました。",
        "filter.refresh": "「とじる」で閉じてから、ホームなど別の画面に移ってガチャに戻ると一覧が更新されます。",
        "filter.zero": "一致が 0 件のときは、ゲームが止まらないよう全件表示になります。",
        "filter.needLogin": "絞り込みを設定するには、先にタイトル画面からログインしてください。",
        "err.expired": "このページの有効期限が切れました。閉じてから開き直してください。",
        "err.cross_site": "送信元が一致しないため拒否しました。",
        "err.no_save": "セーブが見つかりません。タイトル画面からログインし直してください。",
        "err.network": "サーバーに接続できません。しばらくしてから再度お試しください。",
        "err.unknown": "適用に失敗しました。",
        "guide.title": "絞り込みの使い方",
        "guide.current": "現在の条件",
        "guide.query": "検索",
        "guide.group": "シリーズ",
        "guide.years": "年",
        "guide.hideRevival": "復刻を非表示",
        "guide.any": "指定なし",
        "guide.yes": "はい",
        "guide.no": "いいえ",
        "guide.yearRange": "{from}〜{to}",
        "guide.howTo": "使い方",
        "guide.step1": "「特定商取引法の表示」タブで条件を設定し、「適用」を押します。",
        "guide.step2": "「とじる」でこの画面を閉じます。",
        "guide.step3": "ホームなど別の画面に移ってからガチャに戻ると、一覧が更新されます。",
        "guide.dashboard": "PC のダッシュボードの「ガチャ絞り込み」でも設定できます（セーブごとに別々）。",
    },
}
for _key, _label in gf.GROUP_LABELS.items():
    TEXT["zh-TW"]["group." + _key] = _label
    TEXT["ja-JP"]["group." + _key] = gf.GROUP_LABELS_JA[_key]

DEFAULT_LANG = "zh-TW"
_VAR = re.compile(r"\{(\w+)\}")


def _fill(key, values):
    text = TEXT[DEFAULT_LANG][key]
    return _VAR.sub(lambda m: str(values.get(m.group(1), m.group(0))), text)


def _tx(tag, key, attrs="", **values):
    """Element whose text comes from TEXT[key]; the page script re-translates it."""
    data = f' data-v="{html.escape(json.dumps(values, ensure_ascii=False))}"' if values else ""
    return (f'<{tag} data-t="{key}"{data}{attrs}>'
            f'{html.escape(_fill(key, values))}</{tag}>')


def _json_script(value):
    return json.dumps(value, ensure_ascii=False).replace("</", "<\\/")


STYLE = """
:root{color-scheme:dark;--bg:#0e1016;--surface:#151821;--sunken:#11131b;--line:#252a37;
--line-strong:#353b4c;--text:#e7e9ef;--muted:#99a0b2;--accent:#e5638b;--accent-strong:#c4446d;
--ok:#5cc08a;--warn:#e0b354;--danger:#ef6b6b}
*{box-sizing:border-box}
html{-webkit-text-size-adjust:100%}
body{margin:0;padding:16px;background:var(--bg);color:var(--text);line-height:1.6;font-size:14px;
font-family:"Noto Sans TC","Microsoft JhengHei","PingFang TC","Hiragino Sans","Noto Sans JP",sans-serif}
html[lang=ja-JP] body{font-family:"Hiragino Sans","Noto Sans JP","Yu Gothic UI","Meiryo",sans-serif}
header{display:flex;align-items:flex-start;justify-content:space-between;gap:12px;margin-bottom:12px}
h1{font-size:17px;margin:0;font-weight:700}
h2{font-size:13px;margin:0 0 8px;color:var(--muted);font-weight:600}
.sub{margin:2px 0 0;font-size:12px;color:var(--muted)}
.card{background:var(--surface);border:1px solid var(--line);border-radius:10px;padding:14px;margin-bottom:12px}
.note{font-size:12px;color:var(--muted);margin:8px 0 0}
.hint{font-size:12px;color:var(--muted);border-left:2px solid var(--accent);padding:2px 0 2px 10px;margin:0}
table{width:100%;border-collapse:collapse;font-size:13px}
th,td{text-align:left;padding:6px 4px;border-bottom:1px solid var(--line)}
th{color:var(--muted);font-weight:600;font-size:12px}
th.num,td.num{text-align:right;font-variant-numeric:tabular-nums;white-space:nowrap}
label.field{display:block;margin-top:10px}
label.field span{display:block;font-size:12px;color:var(--muted);margin-bottom:4px}
input,select{width:100%;padding:9px 10px;border-radius:6px;border:1px solid var(--line-strong);
background:var(--sunken);color:var(--text);font:inherit}
input:focus-visible,select:focus-visible,button:focus-visible{outline:2px solid var(--accent);outline-offset:2px}
.row{display:flex;gap:10px}.row>label{flex:1}
label.toggle{display:flex;align-items:center;gap:8px;margin-top:12px}
label.toggle input{width:18px;height:18px;accent-color:var(--accent)}
.actions{display:flex;gap:8px;margin-top:14px}
button{min-height:40px;padding:8px 14px;border-radius:6px;border:1px solid var(--line-strong);
background:transparent;color:var(--text);font:inherit;font-weight:600}
button.primary{flex:1;background:var(--accent-strong);border-color:var(--accent-strong);color:#fff}
button.lang{min-height:32px;padding:4px 10px;font-size:12px;font-weight:500;color:var(--muted)}
button:disabled{opacity:.6}
.status{margin:12px 0 0;font-size:13px}
.status.ok{color:var(--ok)}.status.warn{color:var(--warn)}.status.err{color:var(--danger)}
dl{display:grid;grid-template-columns:auto 1fr;gap:4px 14px;margin:0;font-size:13px}
dt{color:var(--muted)}dd{margin:0}
ol{margin:0;padding-left:20px}ol li{margin:4px 0}
"""

SCRIPT = """
(function(){
var T=JSON.parse(document.getElementById('i18n').textContent);
var KEY=%s;
function pick(){
  try{var s=localStorage.getItem(KEY);if(T[s])return s;}catch(e){}
  var ls=navigator.languages||[navigator.language||''];
  for(var i=0;i<ls.length;i++){if(/^ja/i.test(ls[i]))return 'ja-JP';if(/^zh/i.test(ls[i]))return 'zh-TW';}
  return 'zh-TW';
}
var lang=pick();
window.t=function(k,v){
  var s=(T[lang]&&T[lang][k]!=null)?T[lang][k]:(T['zh-TW'][k]!=null?T['zh-TW'][k]:k);
  return s.replace(/\\{(\\w+)\\}/g,function(m,n){return v&&v[n]!=null?v[n]:m;});
};
function render(){
  document.documentElement.lang=lang;
  var els=document.querySelectorAll('[data-t]');
  for(var i=0;i<els.length;i++){var e=els[i];
    e.textContent=t(e.getAttribute('data-t'),JSON.parse(e.getAttribute('data-v')||'{}'));}
  els=document.querySelectorAll('[data-tp]');
  for(i=0;i<els.length;i++)els[i].placeholder=t(els[i].getAttribute('data-tp'));
  var b=document.getElementById('langBtn');
  if(b)b.setAttribute('aria-label',t('lang.switchLabel'));
  if(window.onLang)window.onLang();
}
var b=document.getElementById('langBtn');
if(b)b.addEventListener('click',function(){
  lang=lang==='ja-JP'?'zh-TW':'ja-JP';
  try{localStorage.setItem(KEY,lang);}catch(e){}
  render();
});
render();
})();
""" % json.dumps(LANG_KEY)


def _page(title_key, body, script="", **title_values):
    title = html.escape(_fill(title_key, title_values))
    return (
        "<!doctype html><html lang='zh-TW'><head><meta charset='utf-8'>"
        "<meta name='viewport' content='width=device-width,initial-scale=1'>"
        f"<title>{title}</title><style>{STYLE}</style></head><body>"
        + body +
        f"<script type='application/json' id='i18n'>{_json_script(TEXT)}</script>"
        f"<script>{SCRIPT}</script>"
        + (f"<script>{script}</script>" if script else "")
        + "</body></html>")


def _header(title_html, sub_html=""):
    return ("<header><div>" + title_html + sub_html + "</div>"
            "<button type='button' class='lang' id='langBtn' data-t='lang.switch'>"
            + html.escape(_fill("lang.switch", {})) + "</button></header>")


def _universe():
    return list(gacha_lib.gacha_top().get("gachaList") or []) + gacha_lib._archive_entries()


def detail_page(gid):
    """提供内容 tab: official rates and this banner's pool size."""
    import gacha_archive as ga
    meta = next((m for m in ga.load() if m["id"] == gid), None)
    name = (meta or {}).get("name") or ""
    start = (meta or {}).get("start") or ""
    end = (meta or {}).get("end") or ""
    if not name:
        for g in gacha_lib.gacha_top().get("gachaList") or []:
            if gacha_lib._to_int(g.get("id")) == gid:
                name = g.get("name") or ""
                start = (g.get("startAt") or "")[:10]
                end = (g.get("endAt") or "")[:10]
                break
    title = (f"<h1>{html.escape(name)}</h1>" if name
             else _tx("h1", "detail.unknown", id=gid))
    if start and end:
        sub = _tx("p", "detail.period", " class='sub'", start=start, end=end)
    elif start:
        sub = _tx("p", "detail.since", " class='sub'", start=start)
    else:
        sub = ""

    pool_note = ""
    entry = next((g for g in _universe() if gacha_lib._to_int(g.get("id")) == gid), None)
    if entry is not None:
        try:
            pools = gacha_lib.build_pools(entry, {})
            sum5 = sum(float(r.get("weight") or 0) for r in (pools.get(5) or {}).values())
            pool_note = _tx("p", "pool.summary", " class='note'",
                            n5=len(pools.get(5) or {}), sum5=f"{sum5:.1f}",
                            n4=len(pools.get(4) or {}), n3=len(pools.get(3) or {}),
                            n2=len(pools.get(2) or {}))
        except Exception:
            pool_note = ""

    rows = "".join(
        f"<tr><td>★{rarity}</td><td class='num'>{rate}</td>{_tx('td', 'rates.r' + str(rarity))}</tr>"
        for rarity, rate in ((5, "3.2%"), (4, "10%"), (3, "30%"), (2, "56.8%")))
    body = (
        _header(title, sub)
        + "<section class='card'>" + _tx("h2", "rates.title")
        + "<table><thead><tr>" + _tx("th", "rates.rarity")
        + _tx("th", "rates.rate", " class='num'") + _tx("th", "rates.contents")
        + "</tr></thead><tbody>" + rows + "</tbody></table>"
        + _tx("p", "rates.source", " class='note'") + pool_note
        + (_tx("p", "detail.estimated", " class='note'") if meta and start and end else "")
        + "</section>" + _tx("p", "hint.filter", " class='hint'"))
    return _page("detail.title", body)


def news_page():
    """ガチャ詳細 tab of archived banners; the client sends no banner id."""
    body = (_header(_tx("h1", "detail.title"))
            + "<section class='card'>" + _tx("p", "news.body", " style='margin:0'")
            + "</section>" + _tx("p", "hint.filter", " class='hint'"))
    return _page("detail.title", body)


def filter_page(slot):
    """特定商取引法の表示 tab: the filter form for `slot` (None: not logged in)."""
    if slot is None:
        body = (_header(_tx("h1", "filter.title"))
                + "<section class='card'>" + _tx("p", "filter.needLogin", " style='margin:0'")
                + "</section>")
        return _page("filter.title", body)

    save_id = slot["id"]
    cfg = gf.load_filter(save_id)
    summary = gacha_lib.filter_summary(cfg)
    options = _tx("option", "filter.all", " value=''") + "".join(
        _tx("option", "group." + key,
            f" value='{html.escape(key)}'" + (" selected" if cfg["group"] == key else ""))
        for key in gf.GROUP_LABELS)
    years = summary["years"] or [2024, 2026]
    year_attrs = f" type='number' inputmode='numeric' min='{years[0]}' max='{years[-1]}'"

    def year_value(key):
        return f" value='{cfg[key]}'" if cfg[key] else ""

    body = (
        _header(_tx("h1", "filter.title"),
                _tx("p", "filter.save", " class='sub'", label=slot.get("label") or save_id))
        + "<section class='card'><form id='form'>"
        + "<label class='field'>" + _tx("span", "filter.query")
        + "<input id='q' autocomplete='off' data-tp='filter.query.ph' placeholder='"
        + html.escape(_fill("filter.query.ph", {})) + "' value='"
        + html.escape(cfg["query"], quote=True) + "'></label>"
        + "<label class='field'>" + _tx("span", "filter.group")
        + "<select id='group'>" + options + "</select></label>"
        + "<div class='row'><label class='field'>" + _tx("span", "filter.yearFrom")
        + f"<input id='y0'{year_attrs} placeholder='{years[0]}'{year_value('year_from')}></label>"
        + "<label class='field'>" + _tx("span", "filter.yearTo")
        + f"<input id='y1'{year_attrs} placeholder='{years[-1]}'{year_value('year_to')}></label></div>"
        + "<label class='toggle'><input id='hide' type='checkbox'"
        + (" checked" if cfg["hide_revival"] else "") + ">"
        + _tx("span", "filter.hideRevival") + "</label>"
        + "<div class='actions'><button type='submit' class='primary' id='applyBtn' data-t='filter.apply'>"
        + html.escape(_fill("filter.apply", {})) + "</button>"
        + "<button type='button' id='resetBtn' data-t='filter.reset'>"
        + html.escape(_fill("filter.reset", {})) + "</button></div>"
        + "<p class='status' id='status' role='status' aria-live='polite'></p>"
        + "</form></section>"
        + "<section class='card'>" + _tx("p", "filter.refresh", " style='margin:0'")
        + _tx("p", "filter.zero", " class='note'") + "</section>")
    state = {"token": gf.issue_token(save_id), "applyPath": APPLY_PATH,
             "shown": summary["shown"], "total": summary["total"],
             "fallback": summary["fallback"]}
    script = """
var S=%s,last={kind:'now',v:{shown:S.shown,total:S.total},fallback:S.fallback};
function $(id){return document.getElementById(id);}
function show(){
  var el=$('status'),text;
  if(last.kind==='now')text=t('filter.now',last.v);
  else if(last.kind==='busy')text=t('filter.applying');
  else if(last.kind==='done')text=t('filter.applied',last.v)+' '+t('filter.refresh');
  else text=t('err.'+last.code);
  if(last.fallback&&last.kind!=='err')text+=' '+t('filter.fallback');
  el.textContent=text;
  el.className='status'+(last.kind==='err'?' err':last.fallback?' warn':last.kind==='done'?' ok':'');
}
window.onLang=show;
function send(){
  var p=new URLSearchParams({ft:S.token,query:$('q').value,group:$('group').value,
    year_from:$('y0').value,year_to:$('y1').value,hide_revival:$('hide').checked?'1':'0'});
  last={kind:'busy'};show();$('applyBtn').disabled=$('resetBtn').disabled=true;
  fetch(S.applyPath+'?'+p.toString(),{cache:'no-store',credentials:'same-origin'})
    .then(function(r){return r.json();})
    .then(function(d){
      last=d.ok?{kind:'done',v:{shown:d.shown,total:d.total},fallback:d.fallback}
               :{kind:'err',code:(T_ERR.indexOf(d.error)>=0?d.error:'unknown')};})
    .catch(function(){last={kind:'err',code:'network'};})
    .then(function(){show();$('applyBtn').disabled=$('resetBtn').disabled=false;});
}
var T_ERR=['expired','cross_site','no_save'];
$('form').addEventListener('submit',function(e){e.preventDefault();send();});
$('resetBtn').addEventListener('click',function(){
  $('q').value='';$('group').value='';$('y0').value='';$('y1').value='';$('hide').checked=false;send();});
show();
""" % _json_script(state)
    return _page("filter.title", body, script)


def guide_page(slot):
    """Second tab of the same dialog: the save's filter and how to use it."""
    parts = [_header(_tx("h1", "guide.title"))]
    if slot is not None:
        cfg = gf.load_filter(slot["id"])
        summary = gacha_lib.filter_summary(cfg)

        def value(text):
            return f"<dd>{html.escape(text)}</dd>"

        any_ = _tx("dd", "guide.any")
        query = value(cfg["query"]) if cfg["query"] else any_
        group = (_tx("dd", "group." + cfg["group"])
                 if cfg["group"] in gf.GROUP_LABELS else any_)
        if cfg["year_from"] or cfg["year_to"]:
            years = _tx("dd", "guide.yearRange", **{"from": cfg["year_from"] or "…",
                                                     "to": cfg["year_to"] or "…"})
        else:
            years = any_
        hide = _tx("dd", "guide.yes" if cfg["hide_revival"] else "guide.no")
        parts.append(
            "<section class='card'>" + _tx("h2", "guide.current")
            + _tx("p", "filter.save", " class='sub' style='margin:0 0 8px'",
                  label=slot.get("label") or slot["id"])
            + "<dl>" + _tx("dt", "guide.query") + query + _tx("dt", "guide.group") + group
            + _tx("dt", "guide.years") + years + _tx("dt", "guide.hideRevival") + hide + "</dl>"
            + _tx("p", "filter.now", " class='note'", shown=summary["shown"], total=summary["total"])
            + (_tx("p", "filter.fallback", " class='note'") if summary["fallback"] else "")
            + "</section>")
    parts.append(
        "<section class='card'>" + _tx("h2", "guide.howTo") + "<ol>"
        + _tx("li", "guide.step1") + _tx("li", "guide.step2") + _tx("li", "guide.step3")
        + "</ol>" + _tx("p", "guide.dashboard", " class='note'") + "</section>")
    return _page("guide.title", "".join(parts))


def apply(params):
    """GET APPLY_PATH: save the filter for the save named by the page token.

    Returns (http_status, json_obj).  Error codes match TEXT's err.* keys.
    """
    save_id = gf.verify_token(params.get("ft"))
    if save_id is None:
        return 403, {"ok": False, "error": "expired"}
    if not any(slot.get("id") == save_id for slot in sd.load_state()["slots"]):
        return 409, {"ok": False, "error": "no_save"}
    cfg = gf.save_filter(save_id, {k: params[k] for k in gf.DEFAULTS if k in params})
    return 200, dict(gacha_lib.filter_summary(cfg), ok=True, config=cfg)
