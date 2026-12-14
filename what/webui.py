"""Web 控制台页面（v3：现代化 UI，零外部资源，内网可用）。

用原始字符串保存，避免 Python 把 JS 里的 \n 转成真实换行（历史 bug）。
"""

INDEX_HTML = r"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>what · 本地智能助手</title>
<style>
  :root{
    --chat-max:100%;
    --bg:#0a0d13; --bg2:#0f141d; --card:#141b26; --card2:#101722;
    --line:#1f2a3a; --line2:#2a384d;
    --text:#e6edf7; --muted:#8fa3bd; --muted2:#6c7f99;
    --accent:#4ea1ff; --accent2:#2f81f7; --green:#3fb950; --red:#f85149;
    --user:#12233a; --assist:#111823;
    --radius:14px;
  }
  *{box-sizing:border-box}
  html,body{height:100%}
  body{
    margin:0; background:radial-gradient(1200px 600px at 70% -10%,#122036 0%,var(--bg) 55%);
    color:var(--text); font-family:-apple-system,"Segoe UI","Microsoft YaHei",system-ui,sans-serif;
    font-size:14px; overflow:hidden;
  }
  .app{display:flex; height:100vh}

  /* ---------- 侧边栏 ---------- */
  .sidebar{
    width:252px; flex:none; display:flex; flex-direction:column;
    background:rgba(13,18,27,.92); border-right:1px solid var(--line); padding:14px 10px;
  }
  .brand{display:flex; align-items:center; gap:9px; padding:6px 8px 14px; font-weight:700; letter-spacing:.3px}
  .brand .logo{width:30px; height:30px; border-radius:9px; background:linear-gradient(135deg,#2f81f7,#3fb950);
    display:flex; align-items:center; justify-content:center; font-size:16px}
  .brand .ver{font-size:10.5px; color:var(--muted); border:1px solid var(--line2);
    padding:1px 6px; border-radius:8px; font-weight:500}
  .new-chat{
    width:100%; padding:10px 12px; border-radius:11px; cursor:pointer; font-size:13.5px; font-weight:600;
    color:#eaf3ff; background:linear-gradient(135deg,#1f6feb,#2f81f7); border:1px solid #3b8bff;
    margin-bottom:16px;
  }
  .new-chat:hover{filter:brightness(1.08)}
  .side-label{font-size:11px; color:var(--muted2); letter-spacing:.08em;
    text-transform:uppercase; padding:4px 8px}
  .sessions{flex:1; overflow-y:auto; margin:4px 0 10px}
  .session-item{padding:8px 9px; border-radius:9px; cursor:pointer; border:1px solid transparent;
    margin-bottom:3px}
  .session-item:hover{background:#161f2c}
  .session-item.active{background:#17263c; border-color:#274a76}
  .session-item .t{font-size:12.8px; color:#d5e2f4; white-space:nowrap;
    overflow:hidden; text-overflow:ellipsis}
  .session-item .m{font-size:11px; color:var(--muted2); margin-top:2px;
    white-space:nowrap; overflow:hidden; text-overflow:ellipsis}
  .side-nav{border-top:1px solid var(--line); padding-top:8px; display:flex; flex-direction:column; gap:2px; overflow-y:auto; max-height:42vh}
  .side-nav button{
    text-align:left; background:transparent; border:0; color:#b9c8dd; padding:8px 9px;
    border-radius:9px; font-size:13px; cursor:pointer; display:flex; gap:9px; align-items:center;
  }
  .side-nav button:hover{background:#151e2b; color:#e8f1ff}
  .side-nav button.active{background:#17263c; color:#eaf3ff}
  .side-foot{border-top:1px solid var(--line); padding-top:10px; margin-top:6px}
  .switch{display:flex; align-items:center; gap:8px; font-size:12.5px; color:var(--muted); cursor:pointer}
  .switch input{accent-color:#2f81f7; width:15px; height:15px}

  /* ---------- 主区 ---------- */
  .main{flex:1; min-width:0; display:flex; flex-direction:column}
  .topbar{display:flex; flex-wrap:wrap; align-items:center; gap:10px; padding:11px 18px;
    border-bottom:1px solid var(--line); background:rgba(12,17,25,.8); backdrop-filter:blur(6px)}
  .topbar .title{font-weight:600; font-size:14.5px; color:#eaf2ff; white-space:nowrap}
  .topbar .chips{display:flex; gap:7px; flex-wrap:wrap}
  .chip{font-size:11.5px; color:#a9bdd6; background:#121a26; border:1px solid var(--line);
    padding:3px 9px; border-radius:99px; white-space:nowrap}
  .spacer{flex:1}
  button{font-family:inherit}
  .ghost{background:#151d29; color:#cddcf0; border:1px solid var(--line2); border-radius:9px;
    padding:6px 11px; font-size:12.5px; cursor:pointer}
  .ghost:hover{background:#1b2635}
  .icon-btn{width:32px; height:32px; border-radius:9px; border:1px solid var(--line2);
    background:#151d29; color:#cddcf0; cursor:pointer; font-size:15px; display:none}
  .primary{background:linear-gradient(135deg,#1f6feb,#2f81f7); border:1px solid #3b8bff;
    color:#fff; border-radius:10px; padding:9px 18px; font-size:13.5px; font-weight:600; cursor:pointer}
  .primary:hover{filter:brightness(1.08)}
  .primary:disabled{opacity:.45; cursor:not-allowed}

  .view{flex:1; min-height:0; display:flex; flex-direction:column}
  .hidden{display:none !important}

  /* ---------- 对话 ---------- */
  .log{flex:1; overflow-y:auto; padding:26px 18px 10px}
  .thread{max-width:var(--chat-max,100%); margin:0 auto; display:flex; flex-direction:column; width:100%}
  .msg{display:flex; gap:11px; margin-bottom:20px; align-items:flex-start; width:100%; min-width:0}
  .msg.user{flex-direction:row-reverse}
  .avatar{width:30px; height:30px; border-radius:50%; flex:none; display:flex;
    align-items:center; justify-content:center; font-size:14px; border:1px solid var(--line2)}
  .msg.assistant .avatar{background:linear-gradient(135deg,#16324f,#12233a)}
  .msg.user .avatar{background:linear-gradient(135deg,#1f6feb,#2f81f7); border-color:#3b8bff}
  .bubble{max-width:min(var(--chat-max,100%),92%); min-width:0; overflow-wrap:anywhere; padding:11px 14px; border-radius:14px; line-height:1.68;
    font-size:14px; word-break:break-word; border:1px solid var(--line)}
  .msg.assistant .bubble{background:var(--assist); border-top-left-radius:5px}
  .msg.user .bubble{background:var(--user); border-color:#1d3a5c; border-top-right-radius:5px;
    white-space:pre-wrap; color:#dbe9ff}
  .bubble p{margin:0 0 8px}
  .bubble p:last-child{margin-bottom:0}
  .bubble pre{background:#0a0f17; border:1px solid var(--line); border-radius:10px;
    padding:10px 12px; overflow-x:auto; font-size:12.5px; margin:8px 0}
  .bubble code{background:#0c1420; border:1px solid #1c2839; border-radius:5px;
    padding:1px 5px; font-size:12.5px}
  .bubble pre code{border:0; padding:0; background:transparent}
  .bubble h3{font-size:14.5px; margin:10px 0 6px; color:#cfe4ff}
  .bubble table{border-collapse:collapse; margin:8px 0; font-size:12.5px}
  .bubble th,.bubble td{border:1px solid var(--line2); padding:5px 8px; text-align:left}
  .bubble th{background:#101a28}
  .tool{font-size:12.3px; color:#93a8c4; margin:6px 0 6px 4px; border-left:2px solid var(--line2); max-width:100%;
    padding:3px 0 3px 10px; word-break:break-all; cursor:pointer}
  .tool.ok{border-color:#2b6f45}
  .tool.err{border-color:#7a3b36}
  .tool .name{color:#e3c07f; font-weight:600}
  .history-sep{text-align:center; font-size:11.5px; color:var(--muted2); margin:4px 0 20px}
  .tool .detail{display:none; margin-top:5px; color:#8ea3bf; white-space:pre-wrap;
    background:#0b111a; border-radius:8px; padding:7px 9px}
  .tool.open .detail{display:block}
  .img-attach{max-width:100%; border-radius:10px; border:1px solid var(--line2); margin:4px 0}
  .thinking{color:var(--muted2); font-size:12.5px; margin-top:6px; display:none}
  .typing{display:inline-block; color:var(--muted2); font-size:13px}
  .typing::after{content:"…"; animation:dots 1.2s infinite}
  @keyframes dots{0%{opacity:.2}50%{opacity:1}100%{opacity:.2}}

  /* 欢迎页 */
  .welcome{max-width:var(--chat-max,100%); margin:4vh auto 0; padding:0 8px; text-align:center}
  .welcome h2{font-size:21px; margin:0 0 6px; letter-spacing:.3px}
  .welcome p{color:var(--muted); margin:0 0 22px; font-size:13.5px}
  .cards{display:grid; grid-template-columns:repeat(auto-fit,minmax(200px,1fr)); gap:10px; text-align:left}
  .card{background:var(--card); border:1px solid var(--line); border-radius:12px; padding:12px 14px;
    cursor:pointer}
  .card:hover{border-color:var(--line2); background:#17202d}
  .card .k{font-size:13px; color:#d7e6fa; margin-bottom:4px}
  .card .d{font-size:11.8px; color:var(--muted2); line-height:1.5}

  /* 输入区 */
  .composer{max-width:var(--chat-max,100%); margin:0 auto; width:100%; padding:8px 18px 16px}
  .composer-inner{background:var(--card2); border:1px solid var(--line2);
    border-radius:14px; padding:10px 12px; box-shadow:0 10px 30px rgba(0,0,0,.35)}
  .composer-inner:focus-within{border-color:#2f81f7}
  #input{width:100%; min-height:46px; max-height:180px; resize:none; background:transparent;
    color:var(--text); border:0; outline:0; font-size:14px; line-height:1.55; font-family:inherit;
    padding:2px 0}
  .composer-actions{display:flex; align-items:center; gap:8px; margin-top:6px}
  .composer-actions .status{flex:1; font-size:11.8px; color:var(--muted2)}
  .attach{display:flex; gap:8px; flex-wrap:wrap; margin-bottom:8px}
  .attach .ph{position:relative}
  .attach img{height:52px; border-radius:8px; border:1px solid var(--line2)}
  .attach .x{position:absolute; top:-6px; right:-6px; width:18px; height:18px; border-radius:50%;
    background:#26313f; color:#cbd9ea; border:1px solid var(--line2); font-size:11px;
    cursor:pointer; line-height:16px; text-align:center; padding:0}

  /* ---------- 功能面板 ---------- */
  .panel-wrap{flex:1; overflow-y:auto; padding:24px 22px}
  .panel{max-width:980px; margin:0 auto}
  .panel h2{font-size:16px; margin:0 0 14px; color:#eaf2ff}
  .panel h3{font-size:13px; color:var(--muted); margin:18px 0 8px; font-weight:600}
  .grid{display:grid; grid-template-columns:repeat(auto-fit,minmax(170px,1fr)); gap:10px}
  .stat{background:var(--card); border:1px solid var(--line); border-radius:12px; padding:12px 14px}
  .stat .v{font-size:19px; font-weight:700; color:#eaf3ff}
  .stat .l{font-size:11.5px; color:var(--muted2); margin-top:3px}
  .list .row{display:flex; justify-content:space-between; gap:10px; padding:9px 12px;
    border:1px solid var(--line); border-radius:10px; margin-bottom:6px; cursor:pointer}
  .list .row:hover{border-color:var(--line2); background:#141d2a}
  .list .row .left{min-width:0}
  .list .row .t{font-size:13px; color:#d9e7fa; white-space:nowrap; overflow:hidden;
    text-overflow:ellipsis}
  .list .row .m{font-size:11.5px; color:var(--muted2); margin-top:2px}
  pre.box{background:#0a0f17; border:1px solid var(--line); border-radius:11px; padding:12px 14px;
    white-space:pre-wrap; word-break:break-word; font-size:12.3px; color:#a9bdd6;
    max-height:60vh; overflow:auto}
  .toolbar{display:flex; gap:8px; margin-bottom:12px; flex-wrap:wrap}
  .field{background:#0a0f17; color:var(--text); border:1px solid var(--line2);
    border-radius:10px; padding:9px 11px; font-size:13px; font-family:inherit}
  .field:focus{outline:0; border-color:#2f81f7}

  /* ---------- 模型弹窗 ---------- */
  .overlay{position:fixed; inset:0; background:rgba(3,6,12,.65); z-index:40; display:none}
  .overlay.open{display:block}
  .modal{position:fixed; top:50%; left:50%; transform:translate(-50%,-50%); z-index:41;
    width:min(520px,94vw); background:var(--card); border:1px solid var(--line2);
    border-radius:16px; padding:20px; box-shadow:0 30px 80px rgba(0,0,0,.6)}
  .modal h3{margin:0 0 14px; font-size:15px; color:#eaf2ff}
  .modal .row{display:flex; gap:8px; margin-bottom:9px}
  .modal .row .field{flex:1}
  .muted{color:var(--muted2); font-size:12px; white-space:pre-wrap}
  .danger{background:#7a2e2a; border-color:#a4433b; color:#ffd9d5}
  .danger:hover{background:#8c3530}
  .hl{outline:2px solid #f0b429; border-radius:8px}
  .copy-btn{position:absolute; right:8px; top:6px; font-size:11px; padding:2px 6px;
    border-radius:6px; border:1px solid var(--line2); background:var(--card2);
    color:var(--muted); cursor:pointer; opacity:0; transition:opacity .15s}
  .msg.assistant:hover .copy-btn{opacity:1}
  .msg.assistant{position:relative}
  .sess-actions{display:flex; gap:3px; margin-top:3px; opacity:0}
  .session-item:hover .sess-actions{opacity:1}
  .sess-actions button{font-size:10.5px; padding:1px 5px; border-radius:5px;
    background:#1b2635; border:1px solid var(--line2); color:var(--muted); cursor:pointer}
  .file-chip{display:flex; align-items:center; gap:6px; font-size:11.5px; color:var(--muted);
    border:1px solid var(--line2); border-radius:8px; padding:3px 8px}
  .file-chip .x{cursor:pointer; color:#d99a94; border:0; background:transparent; padding:0}

  @media (max-width: 820px){
    .sidebar{position:fixed; z-index:30; height:100%; transform:translateX(-100%);
      transition:transform .2s; width:270px}
    .sidebar.open{transform:none}
    .icon-btn{display:block}
    .bubble{max-width:92%}
  }

  /* ---------- v24 追加 ---------- */
  .msg{width:100%; min-width:0}
  .bubble table{border-collapse:collapse; margin:8px 0; font-size:12.5px}
  .bubble th,.bubble td{border:1px solid var(--line2); padding:5px 8px}
  .nav-extra{display:flex; flex-wrap:wrap; gap:4px; padding:2px 4px}
  .nav-extra button{font-size:12px; padding:5px 7px}
  #atMenu{position:fixed; left:18px; bottom:90px; width:min(520px,86vw); max-height:240px;
    overflow:auto; background:var(--card); border:1px solid var(--line2); border-radius:10px;
    z-index:20; box-shadow:0 12px 30px rgba(0,0,0,.35)}
  #atMenu div{padding:6px 10px; font-size:12.5px; cursor:pointer; color:var(--text)}
  #atMenu div:hover{background:var(--bg2)}
  #findBar{display:flex; gap:8px; align-items:center; padding:6px 16px; border-bottom:1px solid var(--line)}
  #findBar input{flex:1}
  .find-hit{outline:2px solid #f0b429; border-radius:8px}
  #helpModal .kv{display:grid; grid-template-columns:150px 1fr; gap:6px 12px; font-size:12.5px; color:var(--muted)}
  #helpModal .kv b{color:var(--text)}
  .result-row{display:flex; gap:8px; align-items:center}
  .result-row input{accent-color:#2f81f7}
  .pill{font-size:10.5px; padding:1px 7px; border-radius:99px; border:1px solid var(--line2); color:var(--muted)}
  .pill.on{background:#14351f; border-color:#2b6f45; color:#9ec9a9}
  .pill.off{background:#2a1c1a; border-color:#7a3b36; color:#d99a94}
  .card-mini{background:var(--card); border:1px solid var(--line); border-radius:10px; padding:8px 10px; margin-bottom:6px}
  .card-mini .t{font-size:12.8px; color:var(--text)}
  .card-mini .m{font-size:11.5px; color:var(--muted2); margin-top:2px; white-space:pre-wrap}

  /* v27 */
  .code-wrap{position:relative}
  .code-wrap .code-actions{position:absolute; right:8px; top:6px; display:flex; gap:4px; opacity:0; transition:opacity .15s}
  .code-wrap:hover .code-actions{opacity:1}
  .code-actions button{font-size:10.5px; padding:1px 6px; border-radius:5px; background:var(--card2);
    border:1px solid var(--line2); color:var(--muted); cursor:pointer}
  .outline{background:var(--card2); border:1px solid var(--line); border-radius:10px;
    padding:8px 10px; margin:8px 0; font-size:12px; color:var(--muted)}
  .outline b{color:var(--text); display:block; margin-bottom:4px}
  .outline a{display:block; color:var(--accent); cursor:pointer; padding:2px 0; text-decoration:none}
  .retry-btn{margin-top:6px; font-size:11.5px; padding:3px 10px; border-radius:7px;
    border:1px solid #7a3b36; background:#2a1c1a; color:#ffd9d5; cursor:pointer}
  .session-group{font-size:10.5px; color:var(--muted2); padding:8px 8px 3px}
  .thinking-btn{font-size:12px; padding:5px 8px}
  .thinking-btn.on{background:#14351f; border-color:#2b6f45; color:#9ec9a9}
  .thinking-btn.off{background:#2a1c1a; border-color:#7a3b36; color:#d99a94}

  /* v28 */
  .file-link{color:var(--accent); border-bottom:1px dashed var(--accent); cursor:pointer}
  .suggest{display:flex; gap:6px; flex-wrap:wrap; margin:8px 0 0 4px}
  .suggest button{font-size:11.5px; padding:3px 9px; border-radius:99px; background:var(--card2);
    border:1px solid var(--line2); color:var(--muted); cursor:pointer}
  .suggest button:hover{border-color:var(--accent); color:var(--accent)}
  #healthDot{width:9px; height:9px; border-radius:50%; display:inline-block; background:#8493a8}
  #healthDot.ok{background:#3fb950} #healthDot.bad{background:#f85149}
  .table-save{font-size:10.5px; margin:4px 0 10px; padding:1px 8px; border-radius:6px;
    border:1px solid var(--line2); background:var(--card2); color:var(--muted); cursor:pointer}
  #tourModal .step{font-size:13px; line-height:1.8; color:var(--muted)}
  #tourModal .step b{color:var(--text)}

  /* v30 */
  .pin-btn{position:absolute; left:8px; top:6px; font-size:11px; padding:1px 6px; border-radius:6px; border:1px solid var(--line2); background:var(--card2); color:var(--muted); cursor:pointer; opacity:0}
  .msg:hover .pin-btn{opacity:1}
  #anchorBar{display:flex; gap:6px; flex-wrap:wrap; padding:0 0 6px}
  .anchor-chip{font-size:11px; color:#e0c07a; border:1px solid #6b5520; background:#2a2314; border-radius:99px; padding:2px 8px; display:flex; gap:6px; align-items:center}
  .anchor-chip .x{cursor:pointer; border:0; background:transparent; color:#d99a94; padding:0}

  /* 文件卡片 */
  .file-cards{display:flex; flex-direction:column; gap:6px; margin:8px 0; width:100%}
  .file-card{display:flex; align-items:center; gap:8px; flex-wrap:wrap; background:var(--card2);
    border:1px solid var(--line); border-radius:10px; padding:6px 10px; font-size:12px; color:var(--muted)}
  .file-card .fp{flex:1; min-width:120px; overflow:hidden; text-overflow:ellipsis; white-space:nowrap}
  .file-card button{font-size:11px; padding:3px 9px; border-radius:7px; border:1px solid var(--line2);
    background:var(--card); color:var(--muted); cursor:pointer}

  /* ---------- 浅色主题 ---------- */
  body.light{
    --bg:#f5f7fb; --bg2:#ffffff; --card:#ffffff; --card2:#ffffff;
    --line:#e4e9f2; --line2:#d4dce8;
    --text:#1f2937; --muted:#5b6b82; --muted2:#8493a8;
    --accent:#2563eb; --user:#e8f1ff; --assist:#ffffff;
    background:radial-gradient(1200px 600px at 70% -10%,#dde9ff 0%,#f5f7fb 55%);
    color:#1f2937;
  }
  body.light .sidebar{background:rgba(251,252,255,.95); border-right-color:#e4e9f2}
  body.light .brand .ver{color:#5b6b82; border-color:#d4dce8}
  body.light .new-chat{color:#fff}
  body.light .session-item:hover{background:#eef3fb}
  body.light .session-item.active{background:#e5efff; border-color:#bcd4f7}
  body.light .session-item .t{color:#243247}
  body.light .session-item .m{color:#7b8aa0}
  body.light .side-nav{border-top-color:#e4e9f2}
  body.light .side-nav button{color:#41536b}
  body.light .side-nav button:hover{background:#eef3fb; color:#1f2937}
  body.light .side-nav button.active{background:#e5efff; color:#1d4ed8}
  body.light .side-foot{border-top-color:#e4e9f2}
  body.light .topbar{background:rgba(255,255,255,.85); border-bottom-color:#e4e9f2}
  body.light .topbar .title{color:#0f172a}
  body.light .chip{background:#fff; border-color:#dde5f0; color:#5b6b82}
  body.light .ghost{background:#fff; border-color:#d4dce8; color:#334155}
  body.light .ghost:hover{background:#eef3fb}
  body.light .bubble{color:#1f2937}
  body.light .msg.user .bubble{background:var(--user); border-color:#cfe0ff; color:#1e3a5f}
  body.light .msg.assistant .bubble{background:#fff; border-color:#e4e9f2}
  body.light .avatar{border-color:#d4dce8}
  body.light .msg.assistant .avatar{background:linear-gradient(135deg,#e5efff,#dbe8ff)}
  body.light .tool{color:#5b6b82; border-left-color:#d4dce8}
  body.light .tool .name{color:#9a6b00}
  body.light .bubble pre,body.light .box,body.light pre.box{background:#f7f9fc; border-color:#e4e9f2; color:#334155}
  body.light .bubble code{background:#f1f4f9; border-color:#dde5f0}
  body.light .bubble th,body.light .bubble td{border-color:#dde5f0}
  body.light .bubble th{background:#f3f6fb}
  body.light .composer-inner{background:#fff; border-color:#d4dce8; box-shadow:0 10px 30px rgba(15,23,42,.08)}
  body.light #input{color:#1f2937}
  body.light .stat{background:#fff; border-color:#e4e9f2}
  body.light .stat .v{color:#0f172a}
  body.light .stat .l{color:#7b8aa0}
  body.light .list .row{border-color:#e4e9f2}
  body.light .list .row:hover{background:#f2f6fd; border-color:#cbd7e8}
  body.light .list .row .t{color:#1f2937}
  body.light .list .row .m{color:#7b8aa0}
  body.light .modal{background:#fff; border-color:#d4dce8}
  body.light .overlay{background:rgba(15,23,42,.35)}
  body.light .welcome h2{color:#0f172a}
  body.light .welcome p{color:#5b6b82}
  body.light .card{background:#fff; border-color:#e4e9f2}
  body.light .card:hover{background:#f4f7fd; border-color:#cbd7e8}
  body.light .card .k{color:#1f2937}
  body.light .card .d{color:#7b8aa0}
  body.light .field{background:#fff; border-color:#d4dce8; color:#1f2937}
  body.light .attach img{border-color:#d4dce8}
  body.light .switch{color:#5b6b82}

  /* ---- v32 修复：消息区改用网格，工具/文件卡片永远纵向排列，不被挤成竖条 ---- */
  .msg{display:grid !important; grid-template-columns:30px minmax(0,1fr); column-gap:11px;
       row-gap:6px; align-items:start; width:100%; min-width:0; position:relative}
  .msg .avatar{grid-column:1; grid-row:1}
  .msg .bubble{grid-column:2; grid-row:auto; justify-self:start; max-width:min(var(--chat-max,100%),94%);
       min-width:0; overflow-wrap:anywhere}
  .msg .tool,.msg .file-cards,.msg .outline,.msg .suggest,.msg .history-sep{grid-column:2; min-width:0}
  .msg.user{grid-template-columns:minmax(0,1fr) 30px}
  .msg.user .avatar{grid-column:2}
  .msg.user .bubble{grid-column:1; grid-row:1; justify-self:end; max-width:min(var(--chat-max,100%),94%)}
  .msg.user .tool,.msg.user .file-cards,.msg.user .outline,.msg.user .suggest{grid-column:1}
  .pin-btn{left:auto; right:96px}
  .msg .tool{display:block; white-space:pre-wrap; word-break:break-all; max-width:100%}

  /* ---- v36：整体字号 +15%（不收纳按钮，顶栏允许换行） ---- */
  .topbar{row-gap:6px; padding:8px 12px; gap:6px}
  .topbar .title{font-size:16.5px}
  .chip{font-size:12.5px}
  .ghost{font-size:13px; padding:4px 8px}
  .primary{font-size:14.5px}
  .panel h2{font-size:19px}
  .bubble{font-size:15.5px; line-height:1.75}
  .tool{font-size:13.8px}
  .session-item .t{font-size:14px}
  .session-item .m{font-size:12px}
  .welcome h2{font-size:24px}
  .welcome p{font-size:14px}
  #input{font-size:15.5px}
  .side-nav button{font-size:13.5px}
  .card .k{font-size:14.5px}
  .card .d{font-size:12.8px}
  .composer-actions .status{font-size:12.5px}

/* 任务面板 / 通知 / 图片放大 / 复制表格 */
.chip.bg-active{background:#1f3a5f; color:#cfe6ff; border-color:#2f5f96; cursor:pointer}
.toast{position:fixed; right:18px; bottom:18px; z-index:80; display:flex; flex-direction:column; gap:8px}
.toast .item{background:var(--card); border:1px solid var(--line2); color:var(--text);
  padding:10px 14px; border-radius:10px; box-shadow:0 10px 28px rgba(0,0,0,.35);
  font-size:12.5px; cursor:pointer; max-width:360px}
.toast .item:hover{border-color:var(--accent)}
.img-attach{cursor:zoom-in}
.lightbox{position:fixed; inset:0; z-index:90; background:rgba(0,0,0,.82); display:flex;
  align-items:center; justify-content:center; padding:24px}
.lightbox.hidden{display:none}
.lightbox img{max-width:94vw; max-height:90vh; border-radius:8px; box-shadow:0 20px 60px rgba(0,0,0,.6)}
.lightbox .tip{position:absolute; bottom:18px; color:#ddd; font-size:12px}
.copy-table{font-size:10.5px; margin:4px 6px 10px 0; padding:1px 8px; border-radius:6px;
  border:1px solid var(--line2); background:var(--bg2); color:var(--text); cursor:pointer}
.copy-table:hover{border-color:var(--accent)}
.bg-row{display:flex; align-items:center; gap:8px; padding:8px 10px; border:1px solid var(--line);
  border-radius:8px; margin:6px 0; background:var(--bg2)}
.bg-row .grow{flex:1; min-width:0}
.bg-row .t{font-size:12.5px; color:var(--text); white-space:nowrap; overflow:hidden; text-overflow:ellipsis}
.bg-row .m{font-size:11px; color:var(--muted)}
.bg-row button{font-size:11px; padding:2px 8px}

/* v68.6 数学公式（matplotlib mathtext → SVG，离线渲染） */
.math-inline{display:inline-block; vertical-align:baseline; margin:0 2px}
.math-inline .math-img{position:relative; top:.12em; max-width:100%; height:auto; vertical-align:baseline}
.math-display{display:block; text-align:center; margin:12px 0; overflow-x:auto; overflow-y:hidden}
.math-display .math-img{max-width:100%; height:auto}
body:not(.light) .math-img{filter:invert(.92)}
body:not(.light) .math-display .math-img{filter:invert(.92)}
.math-fallback{font-size:12.5px; padding:1px 6px; border-radius:5px; background:var(--bg2);
  border:1px solid var(--line2); color:var(--text); white-space:pre-wrap; word-break:break-all}

/* v68.6 左右宽度可拖拽：侧栏与聊天区之间的分隔条 */
.splitter{width:6px; flex:none; cursor:col-resize; position:relative; z-index:6;
  background:transparent; touch-action:none}
.splitter::after{content:''; position:absolute; top:0; bottom:0; left:2px; width:2px;
  background:transparent; transition:background .15s}
.splitter:hover::after,.splitter.dragging::after{background:var(--accent,#2f81f7)}
.splitter.dragging{background:rgba(47,129,247,.08)}
@media (max-width:860px){ .splitter{display:none} }
</style>
</head>
<body class="light">
<div class="app">
  <aside class="sidebar" id="sidebar">
    <div class="brand"><div class="logo">🐾</div><div>what</div><div class="ver">JinCe</div></div>
    <button class="new-chat" id="btnNew">＋ 新会话</button>
    <div class="side-label">最近会话</div>
    <div class="sessions" id="sideSessions"></div>
    <div class="side-label">功能面板</div>
    <nav class="side-nav" id="sideNav">
      <button data-view="chat" class="active">💬 <span>对话</span></button>
      <button data-view="stats">📊 <span>统计</span></button>
      <button data-view="search">🔍 <span>搜索</span></button>
      <button data-view="memory">🧠 <span>记忆</span></button>
      <button data-view="skills">🧩 <span>技能</span></button>
      <button data-view="audit">🛡️ <span>审计</span></button>
      <button data-view="batch">⚡ <span>批量</span></button>
    </nav>
    <div class="side-foot">
      <label class="switch"><input type="checkbox" id="autoApprove" checked><span>自动允许写操作</span></label>
    </div>
  </aside>
  <div class="splitter" id="splitter" title="拖动调整左右宽度（双击恢复默认）"></div>

  <section class="main">
    <header class="topbar">
      <button class="icon-btn" id="menuBtn">☰</button>
      <div class="title" id="viewTitle">对话</div>
      <div class="chips">
        <span class="chip" id="modelChip">模型</span>
        <span class="chip" id="ctxChip">上下文</span>
        <span class="chip" id="sessionChip">会话</span>
        <span class="chip" id="bgChip" title="后台任务 / 并行子任务">🛠 任务 0</span>
        <span class="chip" id="transportChip" title="事件传输通道：WS 优先，失败自动回退长轮询/短轮询">⚡ 传输</span>
      </div>
      <span class="spacer"></span>
      <button class="ghost hidden" id="btnStop" title="停止当前任务，并终止正在运行的命令/子进程">⏹ 停止（终止命令）</button>
      <button class="ghost" id="btnExport">⬇ 导出</button>
      <button class="ghost" id="btnTheme">🌙</button>
      <button class="ghost" id="btnCompact">压缩</button>
      <button class="ghost" id="btnChatWidth" title="调整聊天区宽度（点击循环：全宽 → 1800 → 1500 → 1200）">↔ 全宽</button>
      <button class="ghost" id="btnModel">⚙ 模型</button>
    </header>

    <div class="view" id="chatView">
      <div class="log" id="log">
        <div class="thread" id="thread"></div>
        <div class="welcome" id="welcome">
          <h2>what，有什么可以帮你？</h2>
          <p>可以读写本机文件、读 PDF/Office、跑命令、批量处理、查会话与记忆</p>
          <div class="cards">
            <div class="card" data-q="你是谁？当前工作区有什么文件"><div class="k">👉 了解环境</div><div class="d">看看我是谁、工作区里有什么</div></div>
            <div class="card" data-q="读一下 README.md 前 20 行，告诉我这是什么项目"><div class="k">📄 读文件</div><div class="d">大文件会自动分段，不一次灌满上下文</div></div>
            <div class="card" data-q="把 output 目录里最新的 .md 文件找出来，统计行数"><div class="k">🔎 找文件</div><div class="d">限深度限时搜索，不会把盘扫死</div></div>
            <div class="card" data-q="读一下 output 下的 PDF，把里面的表格整理成 markdown"><div class="k">📊 PDF 表格</div><div class="d">自动判断文本页/表格页/扫描页</div></div>
          </div>
        </div>
      </div>
      <div class="composer">
        <div class="composer-inner">
          <div id="anchorBar"></div>
          <div class="attach" id="attachList"></div>
          <textarea id="input" placeholder="输入任务，Enter 发送，Shift+Enter 换行；可粘贴/拖拽图片"></textarea>
          <div class="composer-actions">
            <button class="ghost" id="btnImg" title="选择图片">🖼 图片</button>
            <button class="ghost" id="btnFile" title="上传文件">📎 文件</button>
            <input id="filePick" type="file" accept="image/*" multiple class="hidden">
            <input id="fileAny" type="file" multiple class="hidden">
            <span class="status" id="status">就绪</span>
            <button class="primary" id="sendBtn">发送</button>
          </div>
        </div>
      </div>
    </div>

    <div class="view hidden" id="panelView">
      <div class="panel-wrap"><div class="panel" id="panelBody"></div></div>
    </div>
  </section>
</div>

<div class="overlay" id="overlay"></div>
<div class="modal hidden" id="modal">
  <h3>模型设置</h3>
  <div class="row"><input class="field" id="mUrl" placeholder="接口地址，例如 http://10.0.0.20:8000/v1"></div>
  <div class="row"><input class="field" id="mKey" type="password" placeholder="API Key；留空=不修改；内网 vLLM/Ollama 填 EMPTY"></div>
  <div class="row"><input class="field" id="mModel" placeholder="模型名，例如 Qwen3-27B"><button class="ghost" id="mProbe">获取模型列表</button></div>
  <div class="muted" id="mStatus"></div>
  <pre class="box hidden" id="mList" style="max-height:150px;margin:10px 0"></pre>
  <div class="muted" style="margin-top:10px">运行参数（仅本次运行生效）</div>
  <div class="row"><input class="field" id="pTemp" placeholder="temperature（如 0.3）"><input class="field" id="pMaxTok" placeholder="max_tokens（如 8000）"></div>
  <div class="row"><input class="field" id="pSteps" placeholder="max_steps（如 60）"><input class="field" id="pCtx" placeholder="context_window（0=自动）"></div>
  <div class="row"><input class="field" id="pCompact" placeholder="compact_at（如 150000）"><select class="field" id="pThink"><option value="">思考模式：自动</option><option value="0">关</option><option value="1">开</option></select></div>
  <div class="row"><button class="ghost" id="mSaveParams">保存参数</button><span class="muted" id="pStatus"></span></div>
  <div class="row" style="margin-top:14px;justify-content:flex-end">
    <button class="ghost" id="mClose">关闭</button>
    <button class="primary" id="mApply">测试并应用</button>
  </div>
</div>

<script>
const $ = id => document.getElementById(id);
const _urlTab = new URLSearchParams(location.search).get('tab');
let TAB_ID = (_urlTab || sessionStorage.getItem('ds-tab-id') ||
  (crypto.randomUUID ? crypto.randomUUID() : 'tab-' + Date.now())).slice(0, 64);
sessionStorage.setItem('ds-tab-id', TAB_ID);
// 复制标签页会连 sessionStorage 一起复制，导致两个标签共用同一个后端会话。
// 用 BroadcastChannel 探测：如果已存在同 ID 的标签，就换一个新 ID，保证标签独立。
let _tabChannel = null;
try { _tabChannel = ('BroadcastChannel' in window) ? new BroadcastChannel('ds-tab-registry') : null; } catch (e) { _tabChannel = null; }
const tabIdReady = (async () => {
  if (!_tabChannel) return;
  const base = TAB_ID;
  let conflict = false;
  _tabChannel.onmessage = (e) => {
    const d = e.data || {};
    if (d.type === 'pong' && d.id === TAB_ID) conflict = true;
    if (d.type === 'ping' && d.id === TAB_ID) _tabChannel.postMessage({ type: 'pong', id: TAB_ID });
  };
  _tabChannel.postMessage({ type: 'ping', id: base });
  await new Promise(r => setTimeout(r, 450));
  if (conflict) {
    TAB_ID = ((crypto.randomUUID ? crypto.randomUUID() : 'tab-' + Date.now()) + '-dup').slice(0, 64);
    sessionStorage.setItem('ds-tab-id', TAB_ID);
    _tabChannel.postMessage({ type: 'hello', id: TAB_ID });
  }
})();
const _rawFetch = window.fetch.bind(window);
window.fetch = (url, opts = {}) => {
  try { opts.headers = new Headers(opts.headers || {}); opts.headers.set('X-Tab-Id', TAB_ID); } catch (e) {}
  return _rawFetch(url, opts);
};
const LS_DRAFT = 'ds-draft-';
let currentSession = '';
let lastPayload = null;
let streamEpoch = 0;
let subagentTasks = [];
let notifySeq = 0;
const el = (tag, cls, text) => { const n = document.createElement(tag); if (cls) n.className = cls; if (text !== undefined) n.textContent = text; return n; };
const thread = $('thread');
const logEl = $('log');
const input = $('input');
const sendBtn = $('sendBtn');
const statusEl = $('status');
const welcome = $('welcome');
const autoApprove = $('autoApprove');
let busy = false;
let info = {};
let pendingImages = [];

/* ================================================================
   v67 事件传输 TransportManager：WS → 长轮询 → 短轮询 自动回退
   - 模式来自 /api/tab/info 的 transport（后端 DSAGENT_TRANSPORT=auto|ws|longpoll|poll）
   - 同一时刻只用一种通道：切通道前关闭旧 WS / 中止旧 fetch
   - 统一按 seq 去重续传：事件 i <= lastId 丢弃，since=lastId+1；切通道不丢不重
   - auto：WS 连接失败/断开连续 2 次 → 长轮询；长轮询连续失败 2 次 → 短轮询（地板）
   - 降级记忆：localStorage 记 10 分钟，auto 模式期间刷新页面也先跳过 WS
   - longpoll/poll 模式直接不走 WS；ws 模式仍保留降级兜底（代理掐断场景）
   ================================================================ */
const LS_TRANSPORT_FAIL = 'ds-transport-fail';
const TRANSPORT_MEMORY_MS = 10 * 60 * 1000;
const transportState = {
  mode: 'auto', streaming: false, lastId: -1, epoch: 0,
  ws: null, abortCtrl: null, channel: '',
};

function transportModeName() { return (info && info.transport) || transportState.mode || 'auto'; }
function transportChannels() {
  const mode = transportModeName();
  if (mode === 'poll') return ['poll'];
  if (mode === 'longpoll') return ['longpoll', 'poll'];
  return ['ws', 'longpoll', 'poll'];   // auto / ws：WS 优先，失败按顺序回退
}
function transportLabel(channel) {
  return ({ws: 'WS 推送', longpoll: '长轮询', poll: '短轮询'})[channel] || channel;
}
function setTransportChannel(channel, detail) {
  if (!channel) return;
  transportState.channel = channel;
  const chip = $('transportChip');
  if (!chip) return;
  chip.textContent = '⚡ ' + transportLabel(channel);
  chip.title = '事件传输：' + transportLabel(channel) + (detail ? '（' + detail + '）' : '') +
    '\n后端模式 DSAGENT_TRANSPORT=' + transportModeName() +
    '（auto=WS 优先，连续失败自动回退；longpoll/poll=锁定通道）';
}
function refreshTransportChip() {
  if (transportState.streaming) return;
  const chip = $('transportChip');
  const mode = transportModeName();
  if (chip) {
    chip.title = '事件传输：后端 DSAGENT_TRANSPORT=' + mode +
      '（auto=WS 优先，失败自动回退长轮询/短轮询；行内已显示当前通道）';
  }
  if (mode === 'auto' || mode === 'ws') {
    // auto/ws 保留上一轮实际使用的通道（降级结果可见），没有则显示“WS 优先”
    if (transportState.channel) setTransportChannel(transportState.channel);
    else setTransportChannel('ws', 'WS 优先');
  } else {
    setTransportChannel(mode, '后端模式锁定');
  }
}
function wsTransportUrl(since) {
  const proto = (location.protocol === 'https:') ? 'wss://' : 'ws://';
  // 访问口令（DSAGENT_WEB_TOKEN）时：浏览器 WS 握手自带 cookie，这里再带上 URL token 兜底
  let token = '';
  try { token = new URLSearchParams(location.search).get('token') || ''; } catch (e) {}
  return proto + location.host + '/ws/tab?tab=' + encodeURIComponent(TAB_ID) +
    '&since=' + since + (token ? '&token=' + encodeURIComponent(token) : '');
}
function transportSleep(ms) { return new Promise(r => setTimeout(r, ms)); }
function transportRememberWsFailure() {
  try { localStorage.setItem(LS_TRANSPORT_FAIL, JSON.stringify({channel: 'ws', at: Date.now()})); } catch (e) {}
}
function transportWsRecentlyFailed() {
  try {
    const saved = JSON.parse(localStorage.getItem(LS_TRANSPORT_FAIL) || 'null');
    if (saved && saved.channel === 'ws' && (Date.now() - (saved.at || 0)) < TRANSPORT_MEMORY_MS) return true;
  } catch (e) {}
  return false;
}
function transportClearMemory() { try { localStorage.removeItem(LS_TRANSPORT_FAIL); } catch (e) {} }

/* 中止当前通道（切会话/新一轮时调用；同一时刻只允许一个通道） */
function abortTransport() {
  transportState.epoch += 1;
  const ws = transportState.ws;
  transportState.ws = null;
  if (ws) { try { ws.close(); } catch (e) {} }
  const ctrl = transportState.abortCtrl;
  transportState.abortCtrl = null;
  if (ctrl) { try { ctrl.abort(); } catch (e) {} }
  transportState.streaming = false;
}

/* 统一事件入口：按 seq 去重（切通道不丢不重） */
function transportDeliver(handlers, ev) {
  if (!ev || typeof ev !== 'object') return;
  const eid = parseInt(ev.i, 10);
  if (!isNaN(eid)) {
    if (eid <= transportState.lastId) return;   // 重复事件丢弃
    transportState.lastId = eid;
  }
  try { handlers.onEvent(ev); } catch (e) {}
}
function transportShouldAbort(handlers, epoch) {
  return epoch !== transportState.epoch || !!(handlers.shouldAbort && handlers.shouldAbort());
}

/* ---------- 通道 1：WebSocket（服务端 /ws/tab，12s 心跳，done 后 close 帧） ---------- */
function transportRunWs(handlers, epoch) {
  return new Promise(resolve => {
    let settled = false, opened = false, silentTimer = null, lastFrameAt = Date.now(), connectTimer = null;
    const finish = (outcome) => {
      if (settled) return;
      settled = true;
      if (silentTimer) { try { clearInterval(silentTimer); } catch (e) {} }
      if (connectTimer) { try { clearTimeout(connectTimer); } catch (e) {} }
      const ws = transportState.ws;
      transportState.ws = null;
      if (ws) {
        ws.onopen = ws.onmessage = ws.onerror = ws.onclose = null;
        try { if (ws.readyState <= 1) ws.close(); } catch (e) {}
      }
      resolve(outcome);
    };
    let ws;
    try { ws = new WebSocket(wsTransportUrl(transportState.lastId + 1)); }
    catch (e) { resolve('failed'); return; }
    transportState.ws = ws;
    connectTimer = setTimeout(() => {
      if (!opened) finish(transportShouldAbort(handlers, epoch) ? 'stopped' : 'failed');
    }, 4000);
    ws.onopen = () => {
      opened = true;
      if (connectTimer) { try { clearTimeout(connectTimer); } catch (e) {} connectTimer = null; }
      transportClearMemory();
      setTransportChannel('ws', '实时推送');
      lastFrameAt = Date.now();
      // 看门狗：服务端 12s 心跳，45s 无任何帧视为假死（断网/代理掐断），按 seq 重连
      silentTimer = setInterval(() => {
        if (!settled && Date.now() - lastFrameAt > 45000) finish('failed');
      }, 5000);
    };
    ws.onmessage = (event) => {
      lastFrameAt = Date.now();
      let frame;
      try { frame = JSON.parse(event.data); } catch (e) { return; }
      if (frame.type === 'ping' || frame.type === 'heartbeat') {
        const eid = parseInt(frame.i, 10);   // 心跳水位＝已发出的最大 seq，可安全推进续传起点
        if (!isNaN(eid) && eid > transportState.lastId) transportState.lastId = eid;
        return;
      }
      if (frame.type === 'close') { finish('done'); return; }
      transportDeliver(handlers, frame);
      if (handlers.shouldStop && handlers.shouldStop()) finish('done');
    };
    ws.onerror = () => { if (!opened) finish(transportShouldAbort(handlers, epoch) ? 'stopped' : 'failed'); };
    ws.onclose = () => {
      if (!settled) finish(transportShouldAbort(handlers, epoch) ? 'stopped' : 'failed');
    };
  });
}

/* ---------- 通道 2：长轮询（/api/tab/events?wait=20，保留 v65 稳定参数） ---------- */
async function transportRunLongpoll(handlers, epoch) {
  let connected = false;
  while (true) {
    if (transportShouldAbort(handlers, epoch)) return 'stopped';
    const ctrl = new AbortController();
    transportState.abortCtrl = ctrl;
    const timer = setTimeout(() => { try { ctrl.abort(); } catch (e) {} }, 30000);  // 30s 客户端超时
    let data;
    try {
      const resp = await fetch('/api/tab/events?wait=20&since=' + (transportState.lastId + 1), {signal: ctrl.signal});
      data = await resp.json();
    } catch (e) {
      clearTimeout(timer);
      transportState.abortCtrl = null;
      return transportShouldAbort(handlers, epoch) ? 'stopped' : 'failed';
    }
    clearTimeout(timer);
    transportState.abortCtrl = null;
    if (transportShouldAbort(handlers, epoch)) return 'stopped';
    if (!connected) { connected = true; setTransportChannel('longpoll', '代理环境稳定通道'); }
    const events = (data && data.events) || [];
    for (const ev of events) {
      transportDeliver(handlers, ev);
      if (handlers.shouldStop && handlers.shouldStop()) return 'done';
    }
    if (handlers.isFinished && handlers.isFinished(data)) return 'done';
    await transportSleep(200);   // 200ms 间隔（保留原有稳定性参数）
  }
}

/* ---------- 通道 3：短轮询（wait=0，最保守；网络抖动时退避重试不放弃） ---------- */
async function transportRunPoll(handlers, epoch) {
  let connected = false, failures = 0;
  while (true) {
    if (transportShouldAbort(handlers, epoch)) return 'stopped';
    const ctrl = new AbortController();
    transportState.abortCtrl = ctrl;
    const timer = setTimeout(() => { try { ctrl.abort(); } catch (e) {} }, 10000);
    let data;
    try {
      const resp = await fetch('/api/tab/events?since=' + (transportState.lastId + 1), {signal: ctrl.signal});
      data = await resp.json();
      failures = 0;
    } catch (e) {
      clearTimeout(timer);
      transportState.abortCtrl = null;
      if (transportShouldAbort(handlers, epoch)) return 'stopped';
      failures += 1;
      await transportSleep(failures >= 2 ? 2000 : 1000);   // 网络抖动退避
      continue;
    }
    clearTimeout(timer);
    transportState.abortCtrl = null;
    if (transportShouldAbort(handlers, epoch)) return 'stopped';
    if (!connected) { connected = true; setTransportChannel('poll', '最保守通道'); }
    const events = (data && data.events) || [];
    for (const ev of events) {
      transportDeliver(handlers, ev);
      if (handlers.shouldStop && handlers.shouldStop()) return 'done';
    }
    if (handlers.isFinished && handlers.isFinished(data)) return 'done';
    await transportSleep(200);
  }
}

function transportRunChannel(channel, handlers, epoch) {
  if (channel === 'ws') return transportRunWs(handlers, epoch);
  if (channel === 'longpoll') return transportRunLongpoll(handlers, epoch);
  return transportRunPoll(handlers, epoch);
}

/* ---------- 总控：按模式选通道，失败按 2 次阈值降级，lastId 续传 ---------- */
async function transportStream(handlers) {
  abortTransport();                       // 同一时刻只允许一个通道
  transportState.streaming = true;
  transportState.lastId = -1;             // 每轮从头补发；重复事件由 lastId 去重
  const epoch = transportState.epoch;
  const channels = transportChannels();
  let index = 0;
  if (transportModeName() === 'auto' && channels[0] === 'ws' && transportWsRecentlyFailed()) {
    index = 1;                            // 降级记忆：最近 WS 失败过，先走长轮询
    statusEl.textContent = '上次 WS 不稳定，本轮先走长轮询（10 分钟后重试 WS）';
  }
  let wsFailures = 0, longpollFailures = 0;
  try {
    while (index < channels.length) {
      if (transportShouldAbort(handlers, epoch)) return;
      const channel = channels[index];
      let outcome = 'failed';
      try {
        outcome = await transportRunChannel(channel, handlers, epoch);
      } catch (e) {
        outcome = transportShouldAbort(handlers, epoch) ? 'stopped' : 'failed';
      }
      if (outcome === 'done' || transportShouldAbort(handlers, epoch)) return;
      if (channel === 'ws') {
        wsFailures += 1;
        if (wsFailures >= 2) {
          transportRememberWsFailure();
          const next = channels.indexOf('longpoll') >= 0 ? channels.indexOf('longpoll') : channels.indexOf('poll');
          if (next < 0) return;
          index = next;
          statusEl.textContent = 'WS 连续失败 ' + wsFailures + ' 次，已自动降级到' +
            transportLabel(channels[index]) + '（任务仍在后台跑，进度不会丢）';
          await transportSleep(300);
        } else {
          statusEl.textContent = 'WS 连接中断，正在重连（' + wsFailures + '/2，按 seq 续传）…';
          await transportSleep(400);
        }
      } else if (channel === 'longpoll') {
        longpollFailures += 1;
        if (longpollFailures >= 2) {
          const next = channels.indexOf('poll');
          if (next < 0) return;
          index = next;
          statusEl.textContent = '长轮询连续失败，已降级到短轮询（网络恢复后刷新页面可回 WS）';
          await transportSleep(500);
        } else {
          statusEl.textContent = '长轮询失败，正在重试（1/2）…';
          await transportSleep(600);
        }
      } else {
        return;   // poll 通道自身会一直重试，走到这里说明被中止
      }
    }
  } finally {
    if (epoch === transportState.epoch) {
      transportState.streaming = false;
      refreshTransportChip();
    }
  }
}

/* ---------------- 消息渲染 ---------------- */
/* v68.6 公式渲染：$$..$$ / \[..\] / $..$ / \(..\) → 服务端 SVG（离线、无 CDN、无字体文件依赖）。
   先把公式抽成占位符（代码块/行内代码里的 $ 不处理），markdown 渲染后再替换成 <img>。
   同一公式在页面内只生成一次 img HTML，浏览器用 URL 缓存避免重复请求。 */
const MATH_TOKEN_RE = /[\u0001]M(\d+)[\u0001]/g;
const mathCache = new Map();
function mathHtml(tex, display) {
  const key = (display ? 'd:' : 'i:') + tex;
  if (mathCache.has(key)) return mathCache.get(key);
  // mathtext 不支持完整 LaTeX 环境（矩阵/自定义宏/文本命令等）：降级显示源码，避免裂图
  const unsupported = /\\(begin|end)\{|\\newcommand|\\text\{|\\operatorname\{/.test(tex);
  let html;
  if (unsupported) {
    html = '<code class="math-fallback">' + escapeHtml(tex) + '</code>';
  } else {
    const src = '/api/math/svg?display=' + (display ? 1 : 0) + '&tex=' + encodeURIComponent(tex);
    const cls = display ? 'math-display' : 'math-inline';
    const alt = escapeHtml(tex.replace(/[\\$]/g, '')).slice(0, 200);
    html = '<span class="' + cls + '"><img class="math-img" loading="lazy" alt="' + alt +
      '" data-tex="' + escapeHtml(tex) + '" src="' + src + '"></span>';
  }
  mathCache.set(key, html);
  return html;
}
function wireMathFallbacks(container) {
  /* 服务端 400/网络失败时，把裂图换成公式源码（不让用户看到破图标） */
  if (!container || !container.querySelectorAll) return;
  container.querySelectorAll('img.math-img').forEach((img) => {
    if (img.dataset.wired === '1') return;
    img.dataset.wired = '1';
    img.addEventListener('error', () => {
      const code = document.createElement('code');
      code.className = 'math-fallback';
      code.textContent = img.dataset.tex || img.alt || '';
      img.replaceWith(code);
    });
  });
}
function extractMath(raw) {
  const source = String(raw || '');
  const parts = [];
  let out = '';
  let i = 0;
  const n = source.length;
  const pushMath = (tex, display) => {
    const idx = parts.length;
    parts.push({tex: tex, display: !!display});
    out += '\u0001M' + idx + '\u0001';
  };
  while (i < n) {
    const ch = source[i];
    if (source.startsWith('```', i)) {              // 代码块原样保留
      const end = source.indexOf('```', i + 3);
      const stop = end < 0 ? n : end + 3;
      out += source.slice(i, stop);
      i = stop;
      continue;
    }
    if (ch === '`') {                               // 行内代码原样保留
      const end = source.indexOf('`', i + 1);
      if (end < 0) { out += source.slice(i); break; }
      out += source.slice(i, end + 1);
      i = end + 1;
      continue;
    }
    if (ch === '\\' && i + 1 < n) {
      const next = source[i + 1];
      if (next === '[' || next === '(') {
        const close = next === '[' ? '\\]' : '\\)';
        const end = source.indexOf(close, i + 2);
        if (end > i) {
          pushMath(source.slice(i + 2, end), next === '[');
          i = end + 2;
          continue;
        }
      }
      out += source.slice(i, i + 2);
      i += 2;
      continue;
    }
    if (ch === '$') {
      const display = source.startsWith('$$', i);
      const delimLen = display ? 2 : 1;
      const start = i + delimLen;
      let j = start;
      let found = -1;
      while (j < n && j - start < 4000) {
        if (source[j] === '\\') { j += 2; continue; }
        if (source[j] === '$') {
          if (display ? source[j + 1] === '$' : true) { found = j; break; }
        }
        if (!display && source[j] === '\n') break;
        j += 1;
      }
      if (found > start) {
        const tex = source.slice(start, found).trim();
        const looksMath = display || /[\\^_=+\-*/{}()\[\]<>|]|\d/.test(tex);
        if (tex && looksMath) {
          pushMath(tex, display);
          i = found + delimLen;
          continue;
        }
      }
      out += ch;
      i += 1;
      continue;
    }
    out += ch;
    i += 1;
  }
  return {text: out, parts: parts};
}
function restoreMath(html, parts) {
  MATH_TOKEN_RE.lastIndex = 0;
  let out = html.replace(MATH_TOKEN_RE, (match, idx) => {
    const item = parts[Number(idx)];
    return item ? mathHtml(item.tex, item.display) : match;
  });
  // 独占一行的展示公式：去掉外层 <p>，避免块级元素嵌在段落里
  out = out.replace(/<p>\s*(<span class="math-display">[\s\S]*?<\/span>)\s*<\/p>/g, '$1');
  return out;
}
function escapeHtml(s) {
  return String(s).replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;');
}
function renderMarkdown(text) {
  const math = extractMath(text);
  let s = escapeHtml(math.text);
  s = s.replace(/```(\w*)\n?([\s\S]*?)```/g, (m, lang, code) => '<pre><code>' + code.replace(/\n$/,'') + '</code></pre>');
  // Markdown 表格 → HTML 表格（连续 | 行）
  s = s.replace(/((?:^\|.*\|\s*$(?:\n|$)){2,})/gm, (block) => {
    const rows = block.trim().split('\n').filter(l => l.trim().startsWith('|'));
    if (rows.length < 2) return block;
    let html = '<table>';
    rows.forEach((row, i) => {
      const cells = row.trim().replace(/^\|/, '').replace(/\|$/, '').split('|');
      if (i === 1 && cells.every(c => /^:?-{2,}:?$/.test(c.trim()))) return;
      html += '<tr>' + cells.map(c => (i === 0 ? '<th>' : '<td>') + c.trim() + (i === 0 ? '</th>' : '</td>')).join('') + '</tr>';
    });
    return html + '</table>';
  });
  s = s.replace(/`([^`\n]+)`/g, '<code>$1</code>');
  s = s.replace(/\*\*([^*\n]+)\*\*/g, '<b>$1</b>');
  s = s.replace(/^### (.+)$/gm, '<h3>$1</h3>');
  s = s.replace(/^## (.+)$/gm, '<h3>$1</h3>');
  s = s.replace(/\n{2,}/g, '</p><p>');
  s = s.replace(/\n/g, '<br>');
  return restoreMath('<p>' + s + '</p>', math.parts);
}
function addMsg(role, text) {
  welcome.classList.add('hidden');
  const msg = el('div', 'msg ' + role);
  msg.appendChild(el('div', 'avatar', role === 'user' ? '🧑' : '🐾'));
  const bubble = el('div', 'bubble');
  if (role === 'user') bubble.textContent = text;
  else bubble.innerHTML = renderMarkdown(text || '');
  msg.appendChild(bubble);
  if (role === 'assistant') {
    const copy = el('button', 'copy-btn', '复制');
    copy.onclick = async (e) => {
      e.stopPropagation();
      try {
        await navigator.clipboard.writeText(bubble.innerText || '');
        copy.textContent = '已复制';
        setTimeout(() => copy.textContent = '复制', 1200);
      } catch (err) { copy.textContent = '复制失败'; }
    };
    msg.appendChild(copy);
    const regen = el('button', 'copy-btn', '重新生成');
    regen.style.right = '52px';
    regen.onclick = async (e) => {
      e.stopPropagation();
      if (busy) { statusEl.textContent = '正在执行，先停止再重发'; return; }
      await runChat({mode: 'regenerate', auto_approve: autoApprove.checked}, null);
    };
    msg.appendChild(regen);
  }
  if (role === 'user') {
    const edit = el('button', 'copy-btn', '编辑重发');
    edit.style.right = '8px';
    edit.onclick = async (e) => {
      e.stopPropagation();
      const text = prompt('编辑这条消息并重发（会保留分支）：', bubble.innerText || '');
      if (text === null || !text.trim()) return;
      if (busy) { statusEl.textContent = '正在执行，先停止再重发'; return; }
      await runChat({mode: 'edit_last', text: text.trim(), auto_approve: autoApprove.checked},
                    text.trim() + '（编辑重发）');
    };
    msg.appendChild(edit);
  }
  if (role === 'assistant') { decorateCode(bubble); decorateTables(bubble); linkifyPaths(bubble); wireMathFallbacks(bubble); }
  addPinButton(msg, role, bubble);
  thread.appendChild(msg);
  scrollBottom();
  return {msg, bubble};
}
/* v68.8 助手回合内容排序：过程卡片（工具/子agent/提问/错误）放最上面，
   最终文字回答的气泡固定在最后 → 文字始终显示在工具卡片下面。 */
function addTurnProcess(turn, node) {
  if (turn && turn.bubble && turn.bubble.parentNode === turn.msg) {
    turn.msg.insertBefore(node, turn.bubble);
  } else {
    turn.msg.appendChild(node);
  }
}
function addTool(turn, ok, name, args, preview) {
  const t = el('div', 'tool ' + (ok ? 'ok' : 'err'));
  const head = el('div');
  head.appendChild(el('span', 'name', (ok ? '✓ ' : '✗ ') + name + ' '));
  head.appendChild(document.createTextNode(args || ''));
  t.appendChild(head);
  const detail = el('div', 'detail', preview || '');
  t.appendChild(detail);
  t.onclick = () => t.classList.toggle('open');
  addTurnProcess(turn, t);
}
function addImage(turn, src) {
  const img = el('img', 'img-attach'); img.src = src;
  img.onclick = () => openLightbox(src);
  addTurnProcess(turn, img);
  scrollBottom();
}
function openLightbox(src) {
  let box = document.getElementById('lightbox');
  if (!box) {
    box = el('div', 'lightbox hidden'); box.id = 'lightbox';
    const img = el('img'); img.id = 'lightboxImg';
    const tip = el('div', 'tip', '点击任意位置或按 Esc 关闭');
    box.appendChild(img); box.appendChild(tip);
    box.onclick = () => box.classList.add('hidden');
    document.body.appendChild(box);
  }
  document.getElementById('lightboxImg').src = src;
  box.classList.remove('hidden');
}
document.addEventListener('click', (e) => {
  const img = e.target.closest && e.target.closest('#thread img.img-attach, #thread img');
  if (img && img.src) openLightbox(img.src);
});
document.addEventListener('keydown', (e) => {
  if (e.key === 'Escape') {
    const box = document.getElementById('lightbox');
    if (box) box.classList.add('hidden');
  }
});
function scrollBottom() { logEl.scrollTop = logEl.scrollHeight; }
let pendingSend = null;
function flushPending() {
  if (busy || !pendingSend) return;
  const item = pendingSend;
  pendingSend = null;
  runChat(item.payload, item.label);
}
function setBusy(v) {
  busy = v;
  // 保持输入框可用：忙的时候再发 = 自动打断上一轮并排队新消息
  input.disabled = false;
  sendBtn.disabled = false;
  statusEl.textContent = v ? '正在执行…（可直接再发消息打断并排队）' : '就绪';
  const stop = document.getElementById('btnStop');
  if (stop) stop.classList.toggle('hidden', !v);
}

/* ---------------- 流式事件 ------------- */
/* v68 有界渲染 + 逐帧渲染（借鉴 ccgui：长输出不卡、超长折叠、rAF 合并重绘）
   - 单条消息最多渲染 32k 字符 / 400 行，超出先折叠，点「显示全部」展开；
   - 流式 text 事件只更新 buffer，用 requestAnimationFrame 每帧最多重绘一次。 */
const RENDER_MAX_CHARS = 32000;
const RENDER_MAX_LINES = 400;
let answerPaintScheduled = false;
function paintAnswer(turn, state) {
  if (!turn || !turn.bubble) return;
  const raw = state.answer || '';
  const lines = raw.split('\n');
  const overChars = raw.length > RENDER_MAX_CHARS;
  const overLines = lines.length > RENDER_MAX_LINES;
  if (!overChars && !overLines) {
    turn.bubble.innerHTML = renderMarkdown(raw);
    turn.bubble.dataset.clipped = '';
    decorateCode(turn.bubble); decorateTables(turn.bubble); linkifyPaths(turn.bubble);
    wireMathFallbacks(turn.bubble);
    return;
  }
  const limited = overChars ? raw.slice(0, RENDER_MAX_CHARS) : lines.slice(0, RENDER_MAX_LINES).join('\n');
  turn.bubble.innerHTML = renderMarkdown(limited);
  turn.bubble.dataset.clipped = '1';
  decorateCode(turn.bubble); decorateTables(turn.bubble); linkifyPaths(turn.bubble);
  wireMathFallbacks(turn.bubble);
  const tip = el('div', 'muted');
  tip.style.cssText = 'margin-top:6px;font-size:12px';
  tip.appendChild(document.createTextNode('长内容已折叠（超 ' + (overChars ? RENDER_MAX_CHARS + ' 字符' : RENDER_MAX_LINES + ' 行') + '）；'));
  const btn = el('button', 'ghost', '显示全部');
  btn.onclick = () => {
    turn.bubble.innerHTML = renderMarkdown(raw);
    decorateCode(turn.bubble); decorateTables(turn.bubble); linkifyPaths(turn.bubble);
    wireMathFallbacks(turn.bubble);
    scrollBottom();
  };
  tip.appendChild(btn);
  turn.bubble.appendChild(tip);
}
function scheduleAnswerPaint(turn, state) {
  if (answerPaintScheduled) return;
  answerPaintScheduled = true;
  const raf = window.requestAnimationFrame || function (fn) { return setTimeout(fn, 16); };
  raf(() => {
    answerPaintScheduled = false;
    paintAnswer(turn, state);
    scrollBottom();
  });
}
function applyEvent(ev, turn, state) {
  if (ev.type === 'text') {
    state.answer += ev.text;
    turn.bubble.dataset.raw = state.answer;
    scheduleAnswerPaint(turn, state);   // v68 逐帧渲染（rAF + 有界渲染）
  } else if (ev.type === 'tool_start') addTool(turn, true, '⚙ ' + ev.name, ev.args || '', '');
  else if (ev.type === 'tool_result') addTool(turn, ev.ok, ev.ok ? '结果' : '失败', '', ev.preview || '');
  else if (ev.type === 'image') addImage(turn, ev.data_url);
  else if (ev.type === 'subagent_start') {
    const desc = ev.description || '子任务';
    if (desc.startsWith('并行：')) {
      desc.slice(3).split(/[\/、]/).map(x => x.trim()).filter(Boolean).forEach(name => {
        subagentTasks.push({description: name, status: 'running', start: Date.now()});
      });
    } else {
      subagentTasks.push({description: desc, status: 'running', start: Date.now()});
    }
    const sub = el('div', 'tool subagent');
    sub.textContent = '🤖 子 agent 启动：' + desc + '（层级 ' + (ev.depth || 1) + '）';
    addTurnProcess(turn, sub);
  } else if (ev.type === 'subagent_end') {
    const item = subagentTasks.find(x => x.description === ev.description && x.status === 'running');
    if (item) {
      item.status = 'done'; item.prompt = ev.prompt || 0; item.completion = ev.completion || 0;
      item.elapsed = ((Date.now() - item.start) / 1000).toFixed(1);
    }
    const sub = el('div', 'tool subagent ok');
    sub.textContent = '✅ 子 agent 完成：' + (ev.description || '子任务') + '（' + (ev.prompt || 0) + ' in / ' + (ev.completion || 0) + ' out）';
    addTurnProcess(turn, sub);
  }
  else if (ev.type === 'warn') statusEl.textContent = ev.text || '';
  else if (ev.type === 'info') {
    const d = el('div', 'tool');
    d.appendChild(el('span', 'name', 'ℹ '));
    d.appendChild(document.createTextNode((ev.text || '').slice(0, 600)));
    addTurnProcess(turn, d);
  }
  else if (ev.type === 'error') {
    addTool(turn, false, '错误', '', ev.text || '');
    const retry = el('button', 'retry-btn', '↻ 重试');
    retry.onclick = () => {
      retry.remove();
      runChat(lastPayload || {message: '（重试）', auto_approve: autoApprove.checked}, null);
    };
    addTurnProcess(turn, retry);
  }
  else if (ev.type === 'ask') {
    /* v68 决策卡：模型结构化提问 → 渲染成可点选项，点击即作为下一条消息发送 */
    const card = el('div', 'tool ok');
    const q = el('div');
    q.style.cssText = 'font-weight:600;margin-bottom:6px';
    q.textContent = '🤔 ' + (ev.question || '');
    card.appendChild(q);
    (ev.options || []).forEach((opt, i) => {
      const b = el('button', 'ghost', (i + 1) + ') ' + opt);
      b.onclick = () => { input.value = opt; send(); };
      card.appendChild(b);
    });
    if (ev.allow_custom !== false) card.appendChild(el('div', 'muted', '也可以直接输入自己的答案'));
    addTurnProcess(turn, card);
    scrollBottom();
  }
  else if (ev.type === 'done') { state.done = true; paintAnswer(turn, state); }
  scrollBottom();
}

/* ---------------- 发送 ------------- */
async function runChat(payload, userLabel) {
  lastPayload = payload;
  if (busy) return;
  if (userLabel) addMsg('user', userLabel);
  const turn = addMsg('assistant', '');
  turn.bubble.innerHTML = '<span class="typing">已发送，等待模型…</span>';
  setBusy(true);
  try { localStorage.removeItem(LS_DRAFT + (currentSession || 'default')); } catch (e) {}
  const state = {answer: '', done: false};
  subagentTasks = [];
  const myEpoch = streamEpoch;
  try {
    // 只负责“启动任务”，不依赖长连接读取结果
    const resp = await fetch('/api/tab/chat', {
      method: 'POST', headers: {'Content-Type': 'application/json'},
      body: JSON.stringify(payload)
    });
    if (!resp.ok) {
      const e = await resp.json().catch(() => ({}));
      turn.bubble.textContent = '请求失败：' + (e.error || resp.status);
      setBusy(false); return;
    }
    try { if (resp.body) resp.body.cancel(); } catch (e) {}
    // v67：统一事件通道。auto 先 WS（实时），连续失败 2 次自动回退长轮询，再失败退短轮询；
    // 事件按 seq 去重续传，切通道不丢不重；任务结果仍只来自事件流（发消息只负责启动任务）。
    await transportStream({
      onEvent: ev => applyEvent(ev, turn, state),
      shouldStop: () => state.done,
      isFinished: data => !!data && data.active === false && !!state.answer,
      shouldAbort: () => myEpoch !== streamEpoch,
    });
    if (myEpoch !== streamEpoch) return;
    if (!state.answer) turn.bubble.innerHTML = '<span class="muted">（已停止或没有文字回复）</span>';
    decorateCode(turn.bubble);
    decorateTables(turn.bubble);
    linkifyPaths(turn.bubble);
    addFileCards(turn, turn.bubble, state.answer);
    addOutline(turn, turn.bubble, state.answer);
    addSuggestions(turn, turn.bubble, state.answer);
    notifyDone(state.answer);
  } catch (e) {
    turn.bubble.textContent += '\n[界面异常] ' + e;
  }
  setBusy(false);
  loadInfo();
  if (pendingSend) setTimeout(flushPending, 300);
}

async function send() {
  const text = input.value.trim();
  if (text.startsWith('/') && !pendingImages.length && !pendingFiles.length) {
    input.value = ''; handleSlash(text); return;
  }
  if (!text && !pendingImages.length && !pendingFiles.length) return;
  if (busy) {
    pendingSend = {payload: {message: text || '（见图片）', auto_approve: autoApprove.checked,
                             images: pendingImages.slice()}, label: text || null};
    pendingImages = []; pendingFiles = []; renderAttach();
    input.value = '';
    statusEl.textContent = '已请求打断上一轮，收尾后自动发送这条…';
    await fetch('/api/tab/stop', {method:'POST'});
    return;
  }
  input.value = '';
  autoResize();
  const images = pendingImages.slice();
  const files = pendingFiles.slice();
  pendingImages = []; pendingFiles = []; renderAttach();
  let message = text;
  if (files.length) message += (message ? '\n\n' : '') + '附件：\n' + files.map(f => '- ' + f.path).join('\n');
  if (!message && !images.length) return;
  await runChat({message: message || '（见图片）', auto_approve: autoApprove.checked, images},
                message || null);
}

function handleSlash(raw) {
  const cmd = raw.split(/\s+/)[0].toLowerCase();
  const rest = raw.slice(cmd.length).trim();
  const map = {
    '/model': () => openModel(), '/stats': () => switchView('stats'),
    '/search': () => switchView('search'), '/batch': () => switchView('batch'),
    '/new': () => $('btnNew').click(), '/queue': () => switchView('queue'),
    '/templates': () => switchView('templates'), '/docs': () => switchView('docs'),
    '/results': () => switchView('results'), '/schedule': () => switchView('schedule'),
    '/archive': () => switchView('archive'), '/export': () => $('btnExport').click(),
    '/share': () => $('btnShare').click(), '/stop': () => $('btnStop').click(),
    '/help': () => toggleHelp(), '/memory': () => switchView('memory'),
    '/skills': () => switchView('skills'), '/audit': () => switchView('audit'),
    '/compact': () => $('btnCompact').click(),
  };
  if (cmd === '/find') { toggleFind(rest); return; }
  for (const [name, fn] of Object.entries(map)) {
    if (name === cmd || name.startsWith(cmd + ' ')) { fn(); return; }
  }
  statusEl.textContent = '未知命令：' + cmd + '（Ctrl+/ 查看命令）';
}
function autoResize() {
  input.style.height = 'auto';
  input.style.height = Math.min(input.scrollHeight, 180) + 'px';
}
input.addEventListener('input', autoResize);
input.addEventListener('input', () => {
  try {
    const key = LS_DRAFT + (currentSession || 'default');
    if (input.value) localStorage.setItem(key, input.value);
    else localStorage.removeItem(key);
  } catch (e) {}
});
input.addEventListener('keydown', e => {
  if (e.key === 'Enter' && !e.shiftKey) { e.preventDefault(); send(); }
});

/* ---------------- 信息 ---------------- */
let presetActive = '';
let thinkingSynced = false;
function syncThinkingFromInfo(enableThinking) {
  // 预设/参数里 enable_thinking: null=自动 true=开 false=关，同步到顶部思考按钮
  const mode = (enableThinking === null || enableThinking === undefined)
    ? 'auto' : (enableThinking ? 'on' : 'off');
  try { localStorage.setItem('ds-thinking', mode); } catch (e) {}
  if (typeof updateThinkingBtn === 'function') updateThinkingBtn();
}
async function loadInfo() {
  try {
    const r = await fetch('/api/tab/info'); info = await r.json();
    $('modelChip').textContent = '模型：' + info.model + (info.preset ? ' · 预设:' + info.preset : '');
    $('sessionChip').textContent = '会话：' + info.session_id;
    if (info.context_window) $('ctxChip').textContent = '上下文：' + (info.context_pct || 0).toFixed(0) + '%';
    else $('ctxChip').textContent = '上下文：' + (info.context_tokens || 0).toLocaleString() + ' tokens';
    autoApprove.checked = !!info.auto_approve;
    if (!thinkingSynced && info.thinking !== undefined) {
      thinkingSynced = true;
      syncThinkingFromInfo(info.thinking);
    }
    // v67 事件传输：后端模式（auto|ws|longpoll|poll）→ 前端锁定/优先通道
    transportState.mode = info.transport || 'auto';
    if (!transportState.streaming) refreshTransportChip();
    if (info.session_id && info.session_id !== currentSession) {
      currentSession = info.session_id;
      const draft = localStorage.getItem(LS_DRAFT + currentSession);
      if (draft && !input.value) { input.value = draft; autoResize(); }
    }
    updateThinkingBtn();
    updateHealth(info.model_health);
    try {
      const bg = await (await fetch('/api/tab/background')).json();
      if (bg.active) statusEl.textContent = '后台还有 ' + bg.active + ' 个任务在跑（可切回对应会话查看）';
    } catch (e) {}
    loadSessions();
  } catch (e) {}
}
async function loadSessions() {
  try {
    const r = await (await fetch('/api/sessions?limit=12')).json();
    const box = $('sideSessions'); box.innerHTML = '';
    let lastGroup = '';
    (r.sessions || []).forEach(s => {
      const group = sessionGroupOf(s.updated_at);
      if (group !== lastGroup) {
        lastGroup = group;
        box.appendChild(el('div', 'session-group', group));
      }
      const item = el('div', 'session-item' + (s.id === r.current ? ' active' : ''));
      item.dataset.id = s.id;
      item.appendChild(el('div', 't', (s.pinned ? '📌 ' : '') + (s.title || s.id)));
      item.appendChild(el('div', 'm', (s.updated_at || '').replace('T',' ').slice(0,16) + ' · ' + (s.turns || 0) + ' 轮'));
      const acts = el('div', 'sess-actions');
      const pin = el('button', '', s.pinned ? '取消置顶' : '置顶');
      pin.onclick = async (e) => {
        e.stopPropagation();
        await fetch('/api/session/pin', {method:'POST', headers:{'Content-Type':'application/json'}, body: JSON.stringify({id: s.id, pinned: !s.pinned})});
        loadSessions();
      };
      const ren = el('button', '', '改名');
      ren.onclick = async (e) => {
        e.stopPropagation();
        const title = prompt('会话标题：', s.title || '');
        if (title === null) return;
        await fetch('/api/session/rename', {method:'POST', headers:{'Content-Type':'application/json'}, body: JSON.stringify({id: s.id, title})});
        loadSessions();
      };
      const del = el('button', '', '删除');
      del.onclick = async (e) => {
        e.stopPropagation();
        if (!confirm('删除会话「' + (s.title || s.id) + '」？不可恢复。')) return;
        const d = await (await fetch('/api/session/delete', {method:'POST', headers:{'Content-Type':'application/json'}, body: JSON.stringify({id: s.id})})).json();
        if (!d.ok) statusEl.textContent = '删除失败：' + (d.error || '');
        loadSessions();
      };
      const arc = el('button', '', '归档');
      arc.onclick = async (e) => {
        e.stopPropagation();
        await fetch('/api/session/archive', {method:'POST', headers:{'Content-Type':'application/json'}, body: JSON.stringify({id: s.id, archived: true})});
        statusEl.textContent = '已归档（在「归档」面板恢复）';
        loadSessions();
      };
      acts.appendChild(pin); acts.appendChild(ren); acts.appendChild(arc); acts.appendChild(del);
      item.appendChild(acts);
      item.onclick = async () => {
        statusEl.textContent = busy ? '当前任务继续在后台跑，正在切换会话…' : '正在切换会话…';
        streamEpoch += 1;
        abortTransport();   // 切会话：立刻中止旧事件通道（旧轮的补发/轮询不再占用）
        setBusy(false);
        const res = await fetch('/api/tab/select', {method:'POST', headers:{'Content-Type':'application/json'}, body: JSON.stringify({id: s.id})});
        const d = await res.json();
        if (d.ok) { switchView('chat'); await loadHistory(s.id); loadInfo(); }
        else statusEl.textContent = '切换失败：' + (d.error || res.status);
      };
      box.appendChild(item);
    });
    if (!(r.sessions || []).length) box.appendChild(el('div', 'muted', '还没有历史会话'));
    const more = el('div', 'session-item');
    more.appendChild(el('div', 't', '🗂 全部会话' + (r.total ? '（' + r.total + '）' : '')));
    more.appendChild(el('div', 'm', '搜索/浏览全部历史会话'));
    more.onclick = () => switchView('sessions');
    box.appendChild(more);
  } catch (e) {}
}

/* ---------------- 会话日期分组 ---------------- */
function sessionGroupOf(iso) {
  const date = new Date(String(iso || '').replace(' ', 'T'));
  if (isNaN(date.getTime())) return '更早';
  const now = new Date();
  const startOfToday = new Date(now.getFullYear(), now.getMonth(), now.getDate()).getTime();
  const ts = date.getTime();
  if (ts >= startOfToday) return '今天';
  if (ts >= startOfToday - 86400000) return '昨天';
  if (ts >= startOfToday - 7 * 86400000) return '本周';
  return '更早';
}

/* ---------------- 代码块复制/下载 ---------------- */
function decorateCode(bubble) {
  if (!bubble || !bubble.querySelectorAll) return;
  bubble.querySelectorAll('pre').forEach(pre => {
    if (pre.parentElement && pre.parentElement.classList.contains('code-wrap')) return;
    const wrap = el('div', 'code-wrap');
    pre.parentNode.insertBefore(wrap, pre);
    wrap.appendChild(pre);
    const actions = el('div', 'code-actions');
    const copy = el('button', '', '复制代码');
    copy.onclick = async (e) => {
      e.stopPropagation();
      try { await navigator.clipboard.writeText(pre.innerText || ''); copy.textContent = '已复制'; setTimeout(() => copy.textContent = '复制代码', 1200); } catch (err) {}
    };
    const dl = el('button', '', '下载');
    dl.onclick = (e) => {
      e.stopPropagation();
      const blob = new Blob([pre.innerText || ''], {type: 'text/plain;charset=utf-8'});
      const a = document.createElement('a');
      a.href = URL.createObjectURL(blob); a.download = 'snippet-' + Date.now() + '.txt'; a.click();
      setTimeout(() => URL.revokeObjectURL(a.href), 2000);
    };
    actions.appendChild(copy); actions.appendChild(dl);
    wrap.appendChild(actions);
  });
}

/* ---------------- 文件路径识别（共享） ---------------- */
/* 同时支持：C:\a\b.md、output\a.md、output/a.md、含中文的路径；
   排除 URL、行内代码反引号、全角标点。 */
const FILE_RE_SRC = '(?:[A-Za-z]:[\\\\/][^\\s"\'<>`|（）【】「」，。、；：！？]+|(?:[\\w.\\-\\u4e00-\\u9fa5]+[\\\\/])+[\\w.\\-\\u4e00-\\u9fa5]+\\.(?:md|txt|pdf|docx?|xlsx?|pptx?|csv|json|py|log|bat|cmd|ps1|png|jpe?g|webp|gif|svg|html?))';
function fileRe() { return new RegExp(FILE_RE_SRC, 'g'); }
function cleanPath(p) {
  return (p || '').replace(/^[`"'（(【「]+/, '').replace(/[`"'）)】」，。、；：\]\s]+$/, '').trim();
}
function extractPaths(text) {
  const out = [];
  const re = fileRe();
  let m;
  while ((m = re.exec(text || ''))) {
    const p = cleanPath(m[0]);
    if (!p || p.indexOf('://') >= 0) continue;
    out.push(p);
  }
  return [...new Set(out)];
}

/* ---------------- 生成文件卡片（预览 + 打开文件夹） ---------------- */
function addFileCards(turn, bubble, answer) {
  try {
    const text = (bubble && bubble.innerText) || answer || '';
    const found = extractPaths(text).slice(0, 4);
    if (!found.length) return;
    const box = el('div', 'file-cards');
    found.forEach(path => {
      const card = el('div', 'file-card');
      card.appendChild(el('span', 'fp', '📄 ' + path));
      const pv = el('button', '', '预览');
      pv.onclick = () => openPreview(path);
      const op = el('button', '', '打开文件夹');
      op.onclick = () => openFolder(path);
      card.appendChild(pv); card.appendChild(op);
      box.appendChild(card);
    });
    turn.msg.appendChild(box);
  } catch (e) {}
}

/* ---------------- 长回答自动大纲 ---------------- */
function addOutline(turn, bubble, answer) {
  try {
    const heads = [...bubble.querySelectorAll('h3')];
    if (heads.length < 2) return;
    const box = el('div', 'outline');
    box.appendChild(el('b', '', '大纲（点击跳转）'));
    heads.forEach(h => {
      const a = el('a', '', h.textContent);
      a.onclick = () => h.scrollIntoView({block: 'center', behavior: 'smooth'});
      box.appendChild(a);
    });
    turn.msg.insertBefore(box, bubble);
  } catch (e) {}
}

/* ---------------- 历史消息 ---------------- */
async function loadHistory(sessionId) {
  try {
    const url = '/api/tab/messages' + (sessionId ? '?id=' + encodeURIComponent(sessionId) : '');
    const d = await (await fetch(url)).json();
    const all = d.messages || [];
    thread.innerHTML = '';
    if (!all.length) { welcome.classList.remove('hidden'); return; }
    welcome.classList.add('hidden');
    let limit = Math.min(all.length, 120);
    const render = () => {
      thread.innerHTML = '';
      const msgs = all.slice(-limit);
      if (all.length > limit) {
        const bar = el('div', 'history-sep');
        const btn = el('button', 'ghost', '↑ 显示更早的 ' + (all.length - limit) + ' 条');
        btn.onclick = () => { limit = Math.min(all.length, limit + 200); render(); };
        bar.appendChild(btn);
        thread.appendChild(bar);
      }
      msgs.forEach(m => {
        if (m.role === 'user') {
          addMsg('user', m.text || ('（' + (m.images || 0) + ' 张图片）'));
        } else if (m.role === 'assistant') {
          const turn = addMsg('assistant', m.text || '');
          (m.tools || []).forEach(tc => addTool(turn, true, '⚙ ' + tc.name, tc.args || '', ''));
          if (!m.text && !(m.tools || []).length) turn.msg.remove();
        } else if (m.role === 'tool_call') {
          const chip = el('div', 'tool');
          chip.appendChild(el('span', 'name', '⚙ ' + (m.name || '')));
          chip.appendChild(document.createTextNode(' ' + (m.args || '')));
          chip.onclick = () => chip.classList.toggle('open');
          thread.appendChild(chip);
        } else if (m.role === 'tool') {
          const chip = el('div', 'tool ' + (m.ok ? 'ok' : 'err'));
          chip.textContent = (m.ok ? '  ✓ ' : '  ✗ ') + (m.preview || '');
          chip.onclick = () => chip.classList.toggle('open');
          thread.appendChild(chip);
        }
      });
      if (!thread.querySelector('.msg')) { welcome.classList.remove('hidden'); return; }
      thread.insertBefore(el('div', 'history-sep', '↑ 以上是历史消息，下面是新的对话'), thread.firstChild);
      logEl.scrollTop = logEl.scrollHeight;
    };
    render();
  } catch (e) {
    statusEl.textContent = '加载历史失败：' + e;
  }
}

/* ---------------- 视图切换 ---------------- */
const views = {chat: '对话', stats: '统计', search: '搜索', memory: '记忆', skills: '技能', audit: '审计', batch: '批量', queue: '队列', templates: '模板', docs: '资料', results: '结果', schedule: '定时', archive: '归档', files: '文件', prompt: '提示词', background: '任务面板', extensions: '扩展'};
let panelTimer = null;
function switchView(name) {
  if (panelTimer) { clearTimeout(panelTimer); panelTimer = null; }
  document.querySelectorAll('#sideNav button').forEach(b => b.classList.toggle('active', b.dataset.view === name));
  $('viewTitle').textContent = views[name] || name;
  $('chatView').classList.toggle('hidden', name !== 'chat');
  $('panelView').classList.toggle('hidden', name === 'chat');
  $('sidebar').classList.remove('open');
  if (name === 'chat') return;
  if (EXTRA_VIEWS.includes(name)) loadExtraPanel(name);
  else loadPanel(name);
}
document.querySelectorAll('#sideNav button').forEach(b => b.onclick = () => switchView(b.dataset.view));
document.querySelectorAll('.card').forEach(c => c.onclick = () => { switchView('chat'); input.value = c.dataset.q; autoResize(); input.focus(); });
$('menuBtn').onclick = () => $('sidebar').classList.toggle('open');
$('bgChip').onclick = () => switchView('background');
setInterval(pollTasks, 5000);
setTimeout(pollTasks, 800);

async function loadPanel(name) {
  const box = $('panelBody');
  box.innerHTML = '<h2>加载中…</h2>';
  try {
    if (name === 'stats') {
      const d = await (await fetch('/api/stats')).json();
      const t = d.last_turn || {};
      const cards = [
        ['会话轮数', d.turns || 0], ['总步数', d.steps || 0], ['工具调用', d.tool_calls || 0],
        ['累计耗时', (d.elapsed || 0) + 's'], ['输入 tokens', (d.prompt_tokens || 0).toLocaleString()],
        ['输出 tokens', (d.completion_tokens || 0).toLocaleString()],
        ['上下文占用', (d.context_pct || 0).toFixed(1) + '%'],
        ['压缩阈值', (d.compact_at || 0).toLocaleString()],
      ];
      box.innerHTML = '<h2>运行统计</h2><div class="grid">' +
        cards.map(([l, v]) => '<div class="stat"><div class="v">' + v + '</div><div class="l">' + l + '</div></div>').join('') +
        '</div><h3>上一轮</h3><pre class="box">' +
        '步数：' + (t.steps || 0) + '，工具：' + (t.tool_calls || 0) + '，耗时：' + (t.elapsed || 0) + 's\n' +
        '结束原因：' + (t.end_reason || '-') + '\n待办未完成：' + (t.todos_pending || 0) +
        (t.tools && t.tools.length ? '\n\n工具耗时：\n' + t.tools.map(x => '  ' + x.name + '：' + x.seconds + 's' + (x.ok ? '' : '（失败）')).join('\n') : '') +
        '</pre>';
    } else if (name === 'search') {
      box.innerHTML = '<h2>搜索历史会话</h2>';
      const bar = el('div', 'toolbar');
      const f = el('input', 'field'); f.placeholder = '搜索所有会话（标题+内容），例如 舆情'; f.style.flex = '1';
      const btn = el('button', 'primary', '搜索');
      bar.appendChild(f); bar.appendChild(btn); box.appendChild(bar);
      const out = el('div'); box.appendChild(out);
      const doSearch = async () => {
        const d = await (await fetch('/api/search?q=' + encodeURIComponent(f.value))).json();
        out.innerHTML = '';
        if (!(d.results || []).length) { out.appendChild(el('div', 'muted', '没有找到匹配的会话')); return; }
        const list = el('div', 'list');
        d.results.forEach(r => {
          const row = el('div', 'row');
          const left = el('div', 'left');
          left.appendChild(el('div', 't', (r.title || r.id) + ' · ' + (r.count || 0) + ' 处命中' + (r.title_hit ? '（标题命中）' : '')));
          left.appendChild(el('div', 'm', (r.updated_at || '') + ' · ' + r.id + '  ' + (r.snippet || '').slice(0, 120)));
          row.appendChild(left);
          row.onclick = async () => {
            const res = await fetch('/api/tab/select', {method:'POST', headers:{'Content-Type':'application/json'}, body: JSON.stringify({id: r.id})});
            const sel = await res.json();
            switchView('chat');
            if (!sel.ok) { statusEl.textContent = '切换失败：' + (sel.error || ''); return; }
            await loadHistory(r.id);
            highlightKeyword(f.value);
          };
          list.appendChild(row);
        });
        out.appendChild(list);
      };
      btn.onclick = doSearch;
      f.addEventListener('keydown', e => { if (e.key === 'Enter') doSearch(); });
    } else if (name === 'memory') {
      const d = await (await fetch('/api/memory')).json();
      box.innerHTML = '<h2>长期记忆 AGENTS.md</h2>' +
        '<div class="grid"><div class="stat"><div class="v">' + (d.chars || 0) + '</div><div class="l">字符数 / ' + (d.limit || 3000) + '</div></div>' +
        '<div class="stat"><div class="v">' + (d.entries || 0) + '</div><div class="l">条目数</div></div></div>' +
        '<div class="toolbar" style="margin-top:12px"><button class="ghost" id="btnMemExtract">从当前会话提炼记忆</button><button class="ghost" id="btnMemClean">去重 + 归档</button>' +
        '<button class="primary" id="btnMemSave">保存记忆</button><span class="muted" id="memStatus"></span></div>' +
        '<textarea class="field" id="memEdit" style="width:100%;min-height:320px;font-family:Consolas,monospace"></textarea>';
      $('memEdit').value = d.content || '';
      $('btnMemExtract').onclick = async () => {
        const d = await (await fetch('/api/memory/extract', {method:'POST', headers:{'Content-Type':'application/json'}, body: JSON.stringify({})})).json();
        if (!d.ok || !(d.candidates || []).length) { $('memStatus').textContent = '没提炼到可记的内容'; return; }
        if (!confirm('提炼到 ' + d.candidates.length + ' 条，写入 AGENTS.md？\n\n' + d.candidates.join('\n'))) return;
        const current = [...await (await fetch('/api/memory/entries')).json().then(x => x.items || [])];
        const merged = current.concat(d.candidates.filter(x => !current.includes(x)));
        const r = await (await fetch('/api/memory/entries', {method:'POST', headers:{'Content-Type':'application/json'}, body: JSON.stringify({entries: merged})})).json();
        $('memStatus').textContent = r.ok ? ('已写入，共 ' + r.entries + ' 条') : ('失败：' + (r.error || ''));
      };
      $('btnMemClean').onclick = async () => {
        const r = await (await fetch('/api/memory/clean', {method:'POST'})).json();
        $('memStatus').textContent = '已整理：去重 ' + r.removed_dup + '，归档 ' + r.removed_old + '，保留 ' + r.kept;
        loadPanel('memory');
      };
      $('btnMemSave').onclick = async () => {
        const r = await (await fetch('/api/memory/save', {method:'POST', headers:{'Content-Type':'application/json'}, body: JSON.stringify({content: $('memEdit').value})})).json();
        $('memStatus').textContent = r.ok ? ('已保存（' + r.chars + ' 字符）') : ('保存失败：' + (r.error || ''));
        if (r.ok) loadInfo();
      };
    } else if (name === 'skills') {
      const d = await (await fetch('/api/skills')).json();
      box.innerHTML = '<h2>技能</h2><pre class="box">' + escapeHtml(d.text || '（没有技能）') + '</pre>';
    } else if (name === 'audit') {
      const d = await (await fetch('/api/audit?limit=80')).json();
      const rows = (d.entries || []).map(x =>
        '<div class="row"><div class="left"><div class="t">' + escapeHtml(x.event || '') + '  ' +
        escapeHtml(x.tool || x.path || x.command || x.user || '') +
        '</div><div class="m">' + escapeHtml(x.ts || '') + '</div></div></div>').join('');
      box.innerHTML = '<h2>审计日志</h2><div class="muted" style="margin-bottom:10px">' + escapeHtml(d.path || '') + '</div><div class="list">' + (rows || '<div class="muted">（还没有审计记录）</div>') + '</div>';
    } else if (name === 'batch') {
      box.innerHTML = '<h2>批量任务</h2><div class="muted" style="margin-bottom:10px">一行一个任务；失败的不会中断整批。</div>';
      const ta = el('textarea', 'field'); ta.rows = 8; ta.style.width = '100%'; ta.style.marginBottom = '10px';
      ta.placeholder = '读一下 output/a.pdf 并总结\n读一下 output/b.pdf 并总结';
      const bar = el('progress'); bar.max = 100; bar.value = 0; bar.style.cssText = 'width:100%;height:10px;margin:8px 0';
      const run = el('button', 'primary', '开始批量');
      const stop = el('button', 'ghost danger hidden', '停止批量');
      const out = el('pre', 'box', '');
      const actions = el('div', 'toolbar'); actions.appendChild(run); actions.appendChild(stop);
      box.appendChild(ta); box.appendChild(actions); box.appendChild(bar); box.appendChild(out);
      run.onclick = async () => {
        const tasks = ta.value.split('\n').map(s => s.trim()).filter(Boolean);
        if (!tasks.length) { out.textContent = '请先填任务'; return; }
        run.disabled = true; stop.classList.remove('hidden'); bar.value = 0;
        out.textContent = '执行中…\n';
        const resp = await fetch('/api/batch', {method:'POST', headers:{'Content-Type':'application/json'}, body: JSON.stringify({tasks, auto_approve: autoApprove.checked})});
        const reader = resp.body.getReader(); const dec = new TextDecoder(); let buf = '';
        while (true) {
          const {done, value} = await reader.read(); if (done) break;
          buf += dec.decode(value, {stream:true});
          const parts = buf.split('\n\n'); buf = parts.pop();
          for (const p of parts) {
            const line = p.split('\n').find(l => l.startsWith('data: ')); if (!line) continue;
            let ev; try { ev = JSON.parse(line.slice(6)); } catch (e) { continue; }
            if (ev.type === 'batch_start') {
              out.textContent += '▶ [' + ev.index + '/' + ev.total + '] ' + ev.task + '\n';
              bar.value = Math.round((ev.index - 1) / ev.total * 100);
            } else if (ev.type === 'batch_done') {
              out.textContent += (ev.status === 'ok' ? '  ✓ ' : '  ✗ ') + (ev.answer || ev.error || '') + '\n';
              bar.value = Math.round(ev.index / (ev.total || 1) * 100);
            } else if (ev.type === 'batch_end') {
              out.textContent += '\n完成：成功 ' + ev.ok + ' / 失败 ' + ev.failed + '\n';
              bar.value = 100;
              run.disabled = false; stop.classList.add('hidden');
            }
            out.scrollTop = out.scrollHeight;
          }
        }
      };
      stop.onclick = async () => { await fetch('/api/batch/stop', {method:'POST'}); out.textContent += '\n[已请求停止，当前任务结束后停止]\n'; };
    }
  } catch (e) { box.innerHTML = '<h2>加载失败</h2><pre class="box">' + escapeHtml(String(e)) + '</pre>'; }
}

/* ---------------- 附件（图片 + 任意文件） ---------------- */
let pendingFiles = [];
async function uploadFile(file) {
  if (!file) return;
  const limitMb = (info && info.max_upload_mb) || 100;
  if (file.size > limitMb * 1024 * 1024) { statusEl.textContent = '文件超过 ' + limitMb + 'MB'; return; }
  statusEl.textContent = '上传中：' + file.name;
  const data = await new Promise((resolve, reject) => {
    const fr = new FileReader();
    fr.onload = () => resolve(String(fr.result || '').split(',')[1] || '');
    fr.onerror = reject;
    fr.readAsDataURL(file);
  });
  try {
    const r = await (await fetch('/api/upload', {method:'POST', headers:{'Content-Type':'application/json'}, body: JSON.stringify({name: file.name, data})})).json();
    if (!r.ok) { statusEl.textContent = '上传失败：' + (r.error || ''); return; }
    pendingFiles.push({name: r.name, path: r.path, size: r.size});
    statusEl.textContent = '已上传：' + r.path;
    renderAttach();
  } catch (e) { statusEl.textContent = '上传失败：' + e; }
}

/* ---------------- 图片 ---------------- */
function renderAttach() {
  const box = $('attachList'); box.innerHTML = '';
  pendingImages.forEach((src, i) => {
    const ph = el('div', 'ph');
    const img = el('img'); img.src = src;
    const x = el('button', 'x', '×');
    x.onclick = () => { pendingImages.splice(i, 1); renderAttach(); };
    ph.appendChild(img); ph.appendChild(x); box.appendChild(ph);
  });
  pendingFiles.forEach((f, i) => {
    const chip = el('div', 'file-chip');
    chip.appendChild(document.createTextNode('📎 ' + f.name));
    const x = el('button', 'x', '×');
    x.onclick = () => { pendingFiles.splice(i, 1); renderAttach(); };
    chip.appendChild(x); box.appendChild(chip);
  });
}
function addFile(file) {
  if (!file || !file.type.startsWith('image/')) return;
  const cap = (info && info.max_images) || 4;
  if (pendingImages.length >= cap) { statusEl.textContent = '最多 ' + cap + ' 张图片'; return; }
  const reader = new FileReader();
  reader.onload = () => { pendingImages.push(reader.result); renderAttach(); };
  reader.readAsDataURL(file);
}
input.addEventListener('paste', e => {
  for (const it of (e.clipboardData || {}).items || []) if (it.type.startsWith('image/')) addFile(it.getAsFile());
});
document.addEventListener('dragover', e => e.preventDefault());
document.addEventListener('drop', e => {
  e.preventDefault();
  for (const f of e.dataTransfer.files) {
    if (f.type && f.type.startsWith('image/')) addFile(f); else uploadFile(f);
  }
});
$('btnImg').onclick = () => $('filePick').click();
$('filePick').onchange = e => { for (const f of e.target.files) addFile(f); e.target.value = ''; };
$('btnFile').onclick = () => $('fileAny').click();
$('fileAny').onchange = e => { for (const f of e.target.files) uploadFile(f); e.target.value = ''; };

/* ---------------- 其它按钮 ---------------- */
$('btnNew').onclick = async () => {
  const r = await (await fetch('/api/tab/reset', {method:'POST'})).json();
  thread.innerHTML = ''; welcome.classList.remove('hidden'); historyLoaded = true;
  $('sessionChip').textContent = '会话：' + r.session_id;
  loadInfo(); switchView('chat');
};
$('btnCompact').onclick = async () => {
  statusEl.textContent = '压缩中…';
  const d = await (await fetch('/api/compact', {method:'POST'})).json();
  statusEl.textContent = d.ok ? '上下文已压缩' : ('未压缩：' + (d.error || '无需压缩'));
  loadInfo();
};
sendBtn.onclick = send;

/* ---------------- 模型设置 ---------------- */
const overlay = $('overlay');
function openModel() {
  $('modal').classList.remove('hidden'); overlay.classList.add('open');
  $('mUrl').value = info.base_url || ''; $('mKey').value = ''; $('mModel').value = info.model || '';
  $('mStatus').textContent = '当前：' + (info.model || '') + ' @ ' + (info.base_url || '');
  $('mList').classList.add('hidden');
  loadModelParams();
}
function closeModel() { $('modal').classList.add('hidden'); overlay.classList.remove('open'); }
$('btnModel').onclick = openModel;
$('mClose').onclick = closeModel;
overlay.onclick = closeModel;
$('mProbe').onclick = async () => {
  $('mStatus').textContent = '获取中…';
  const r = await fetch('/api/model/probe', {method:'POST', headers:{'Content-Type':'application/json'},
    body: JSON.stringify({url: $('mUrl').value, key: $('mKey').value})});
  const d = await r.json();
  if (!d.ok) { $('mStatus').textContent = '✗ ' + d.error; return; }
  $('mStatus').textContent = '✓ 找到 ' + d.models.length + ' 个模型';
  $('mList').classList.remove('hidden'); $('mList').textContent = d.models.join('\n');
  if (d.models.length && !$('mModel').value) $('mModel').value = d.models[0];
};
$('mApply').onclick = async () => {
  $('mStatus').textContent = '测试中…';
  const r = await fetch('/api/model/apply', {method:'POST', headers:{'Content-Type':'application/json'},
    body: JSON.stringify({url: $('mUrl').value, key: $('mKey').value, model: $('mModel').value, persist: true})});
  const d = await r.json();
  if (!d.ok) { $('mStatus').textContent = '✗ ' + d.error; return; }
  $('mStatus').textContent = '✓ 已切换：' + d.model + ' @ ' + d.base_url + '\n测试回复：' + (d.reply || '');
  loadInfo();
};

/* ---------------- 停止 / 导出 / 复制 ---------------- */
$('btnStop').onclick = async () => {
  statusEl.textContent = '已请求停止：正在终止当前命令及其子进程…';
  await fetch('/api/tab/stop', {method:'POST'});
};
$('btnExport').onclick = async () => {
  const d = await (await fetch('/api/tab/export')).json();
  if (!d.ok) { statusEl.textContent = '导出失败：' + (d.error || ''); return; }
  const blob = new Blob([d.markdown], {type: 'text/markdown;charset=utf-8'});
  const a = document.createElement('a');
  a.href = URL.createObjectURL(blob);
  a.download = 'what-' + (d.session_id || 'session') + '.md';
  a.click();
  setTimeout(() => URL.revokeObjectURL(a.href), 2000);
  statusEl.textContent = '已导出 Markdown';
};
function highlightKeyword(keyword) {
  const kw = (keyword || '').trim().toLowerCase();
  if (!kw) return;
  let first = null;
  document.querySelectorAll('#thread .msg .bubble').forEach(b => {
    if ((b.innerText || '').toLowerCase().includes(kw)) {
      b.classList.add('hl');
      if (!first) first = b;
    }
  });
  if (first) first.scrollIntoView({block: 'center', behavior: 'smooth'});
  else statusEl.textContent = '会话里没有直接命中，可发消息追问';
}

/* ---------------- 模型参数 ---------------- */
async function loadModelParams() {
  try {
    const d = await (await fetch('/api/model/params')).json();
    $('pTemp').value = d.temperature ?? '';
    $('pMaxTok').value = d.max_tokens ?? '';
    $('pSteps').value = d.max_steps ?? '';
    $('pCtx').value = d.context_window ?? 0;
    $('pCompact').value = d.compact_at ?? '';
    $('pThink').value = d.enable_thinking === null ? '' : (d.enable_thinking ? '1' : '0');
  } catch (e) {}
}
$('mSaveParams').onclick = async () => {
  const num = v => v === '' ? null : Number(v);
  const body = {
    temperature: num($('pTemp').value), max_tokens: num($('pMaxTok').value),
    max_steps: num($('pSteps').value), context_window: num($('pCtx').value),
    compact_at: num($('pCompact').value),
    enable_thinking: $('pThink').value === '' ? null : $('pThink').value === '1',
  };
  const d = await (await fetch('/api/model/params/set', {method:'POST', headers:{'Content-Type':'application/json'}, body: JSON.stringify(body)})).json();
  $('pStatus').textContent = d.ok ? '已保存（本次运行）' : ('失败：' + (d.error || ''));
  if (d.ok) loadInfo();
};

/* ---------------- 断点续流（刷新后继续显示） ---------------- */
async function resumeActive() {
  setBusy(true);
  const turn = addMsg('assistant', '');
  turn.bubble.innerHTML = '<span class="typing">该标签页还有任务在后台执行，正在恢复进度…（点右上角停止可中断）</span>';
  const state = {answer: '', done: false};
  const myEpoch = streamEpoch;
  try {
    // v67：同样走统一事件通道（从 since=0 补发历史 + lastId 去重，切换通道不重不漏）
    await transportStream({
      onEvent: ev => applyEvent(ev, turn, state),
      shouldStop: () => state.done,
      isFinished: data => !!data && data.active === false,
      shouldAbort: () => myEpoch !== streamEpoch,
    });
  } catch (e) { /* 恢复失败不阻塞页面，状态栏已给出降级提示 */ }
  if (!state.answer) turn.bubble.innerHTML = '<span class="muted">（本轮没有文字输出）</span>';
  setBusy(false);
  loadInfo();
}


/* ================================================================
   v24：扩展功能
   ================================================================ */
const EXTRA_VIEWS = ['queue', 'templates', 'docs', 'results', 'schedule', 'archive', 'files', 'prompt', 'sessions', 'background', 'extensions'];

/* 扩展导航按钮 */
(function addExtraNav() {
  const nav = $('sideNav');
  const items = [
    ['queue', '🧵 队列'], ['templates', '📋 模板'], ['docs', '📚 资料'],
    ['results', '🗂 结果'], ['schedule', '⏰ 定时'], ['archive', '🗄 归档'], ['files', '📄 文件'], ['prompt', '📝 提示词'], ['sessions', '🗂 全部会话'], ['background', '🛠 任务面板'], ['extensions', '🧩 扩展'],
  ];
  items.forEach(([view, label]) => {
    const b = el('button', '', label);
    b.dataset.view = view;
    b.onclick = () => switchView(view);
    nav.appendChild(b);
  });
})();

/* 分享按钮 */
(function addShareBtn() {
  const btn = document.createElement('button');
  btn.className = 'ghost'; btn.id = 'btnShare'; btn.textContent = '🔗 分享';
  const exportBtn = $('btnExport');
  exportBtn.parentNode.insertBefore(btn, exportBtn.nextSibling);
  btn.onclick = async () => {
    const d = await (await fetch('/api/share', {method:'POST', headers:{'Content-Type':'application/json'}, body: JSON.stringify({})})).json();
    if (!d.ok) { statusEl.textContent = '分享失败：' + (d.error || ''); return; }
    const url = location.origin + d.url;
    try { await navigator.clipboard.writeText(url); statusEl.textContent = '分享链接已复制：' + url; }
    catch (e) { prompt('分享链接：', url); }
  };
})();

/* 帮助弹窗 */
function toggleHelp() {
  let modal = $('helpModal');
  if (!modal) {
    document.body.insertAdjacentHTML('beforeend', `
      <div class="modal hidden" id="helpModal" style="width:min(520px,94vw)">
        <h3>快捷键 &amp; 斜杠命令</h3>
        <div class="kv">
          <b>Ctrl+K</b><span>搜索历史会话</span>
          <b>Ctrl+Enter</b><span>发送消息</span>
          <b>Esc</b><span>停止任务 / 关闭弹窗</span>
          <b>Ctrl+/</b><span>快捷键与命令帮助</span>
          <b>Ctrl+F</b><span>会话内搜索（上一个/下一个）</span>
          <b>@</b><span>输入框里打 @ 补全文件路径</span>
        </div>
        <br><div class="kv">
          <b>/model /stats /search /batch</b><span>打开对应面板</span>
          <b>/new /queue /templates /docs</b><span>新会话 / 队列 / 模板 / 资料检索</span>
          <b>/results /schedule /archive</b><span>结果对比 / 定时任务 / 归档</span>
          <b>/export /share /stop /find 关键词</b><span>导出 / 分享 / 停止 / 会话内搜索</span>
          <b>/memory /skills /audit /compact</b><span>记忆 / 技能 / 审计 / 压缩</span>
        </div>
        <div class="row" style="justify-content:flex-end;margin-top:14px"><button class="primary" id="helpClose">知道了</button></div>
      </div>`);
    modal = $('helpModal');
    $('helpClose').onclick = () => modal.classList.add('hidden');
    modal.onclick = (e) => { if (e.target === modal) modal.classList.add('hidden'); };
  }
  modal.classList.toggle('hidden');
}

/* @ 文件补全 */
let atTimer = null;
input.addEventListener('input', () => {
  const val = input.value;
  const m = val.match(/(?:^|\s)@([^\s@]*)$/);
  const menu = $('atMenu');
  if (!m) { if (menu) menu.remove(); return; }
  const q = m[1];
  clearTimeout(atTimer);
  atTimer = setTimeout(async () => {
    try {
      const d = await (await fetch('/api/files?q=' + encodeURIComponent(q))).json();
      let box = $('atMenu');
      if (!d.files || !d.files.length) { if (box) box.remove(); return; }
      if (!box) { box = el('div'); box.id = 'atMenu'; document.body.appendChild(box); }
      box.innerHTML = '';
      d.files.slice(0, 20).forEach(path => {
        const row = el('div', '', '@ ' + path);
        row.onclick = () => {
          input.value = val.slice(0, val.length - m[0].length) + (m[0].startsWith(' ') ? ' ' : '') + '@' + path + ' ';
          box.remove(); input.focus(); autoResize();
        };
        box.appendChild(row);
      });
    } catch (e) {}
  }, 150);
});

/* 会话内搜索 */
let findHits = [], findIndex = -1;
function toggleFind(keyword) {
  let bar = $('findBar');
  if (!bar) {
    bar = el('div'); bar.id = 'findBar';
    bar.innerHTML = '<input class="field" id="findInput" placeholder="当前会话内搜索（Enter 下一个，Shift+Enter 上一个）">' +
      '<button class="ghost" id="findPrev">上一个</button><button class="ghost" id="findNext">下一个</button>' +
      '<button class="ghost" id="findClose">关闭</button>';
    const chat = $('chatView');
    chat.insertBefore(bar, $('log'));
    $('findClose').onclick = () => { bar.remove(); findHits = []; findIndex = -1; };
    $('findInput').addEventListener('keydown', e => {
      if (e.key === 'Enter') { e.preventDefault(); e.shiftKey ? findStep(-1) : findStep(1); }
    });
    $('findNext').onclick = () => findStep(1);
    $('findPrev').onclick = () => findStep(-1);
  }
  $('findInput').value = keyword || '';
  runFind();
  $('findInput').focus();
}
function runFind() {
  document.querySelectorAll('#thread .bubble').forEach(b => b.classList.remove('find-hit'));
  findHits = []; findIndex = -1;
  const kw = ($('findInput') && $('findInput').value || '').trim().toLowerCase();
  if (!kw) return;
  document.querySelectorAll('#thread .msg .bubble').forEach(b => {
    if ((b.innerText || '').toLowerCase().includes(kw)) findHits.push(b);
  });
  statusEl.textContent = '会话内命中 ' + findHits.length + ' 处';
  if (findHits.length) findStep(0);
}
function findStep(delta) {
  if (!findHits.length) return;
  findIndex = (findIndex + delta + findHits.length) % findHits.length;
  findHits.forEach(b => b.classList.remove('find-hit'));
  const target = findHits[findIndex];
  target.classList.add('find-hit');
  target.scrollIntoView({block: 'center', behavior: 'smooth'});
  statusEl.textContent = '第 ' + (findIndex + 1) + '/' + findHits.length + ' 处';
}

/* 完成通知 */
let notifyPermissionAsked = false;
function notifyDone(answer) {
  if (!document.hidden) return;
  try {
    if ('Notification' in window && Notification.permission === 'default' && !notifyPermissionAsked) {
      notifyPermissionAsked = true;
      Notification.requestPermission();
    }
    if ('Notification' in window && Notification.permission === 'granted') {
      new Notification('what 任务完成', {body: (answer || '').slice(0, 80) || '任务已完成'});
    }
  } catch (e) {}
  try {
    const ctx = new (window.AudioContext || window.webkitAudioContext)();
    const osc = ctx.createOscillator(); const gain = ctx.createGain();
    osc.connect(gain); gain.connect(ctx.destination);
    osc.frequency.value = 880; gain.gain.value = 0.05;
    osc.start(); osc.stop(ctx.currentTime + 0.15);
  } catch (e) {}
  let count = 0;
  const timer = setInterval(() => {
    document.title = (count % 2 ? '【完成】' : '🔔 任务完成') + ' what';
    if (++count > 6 || !document.hidden) { clearInterval(timer); document.title = 'what · 本地智能助手'; }
  }, 700);
}
window.addEventListener('focus', () => { document.title = 'what · 本地智能助手'; });

/* 快捷键 */
document.addEventListener('keydown', (e) => {
  if (e.ctrlKey && !e.shiftKey && e.key.toLowerCase() === 'k') {
    e.preventDefault(); switchView('search');
    setTimeout(() => { const f = document.querySelector('#panelBody input'); if (f) f.focus(); }, 150);
  } else if (e.ctrlKey && e.key === 'Enter') {
    e.preventDefault(); send();
  } else if (e.ctrlKey && e.key === '/') {
    e.preventDefault(); toggleHelp();
  } else if (e.ctrlKey && !e.shiftKey && e.key.toLowerCase() === 'f') {
    if (!$('chatView').classList.contains('hidden')) { e.preventDefault(); toggleFind(); }
  } else if (e.key === 'Escape') {
    if (busy) { $('btnStop').click(); return; }
    const help = $('helpModal'); if (help) help.classList.add('hidden');
    const modal = $('modal'); if (modal) { modal.classList.add('hidden'); $('overlay').classList.remove('open'); }
    if ($('atMenu')) $('atMenu').remove();
  }
});

/* ---------------- 扩展面板 ---------------- */
function extraPanelShell(box, title, bodyHtml) {
  box.innerHTML = '<h2>' + title + '</h2>' + bodyHtml;
}

async function loadExtraPanel(name) {
  const box = $('panelBody');
  box.innerHTML = '<h2>加载中…</h2>';
  try {
    if (name === 'queue') return queuePanel(box);
    if (name === 'templates') return templatesPanel(box);
    if (name === 'docs') return docsPanel(box);
    if (name === 'results') return resultsPanel(box);
    if (name === 'schedule') return schedulePanel(box);
    if (name === 'archive') return archivePanel(box);
    if (name === 'files') return filesPanel(box);
    if (name === 'prompt') return promptPanel(box);
    if (name === 'sessions') return sessionsPanel(box);
    if (name === 'background') return backgroundPanel(box);
    if (name === 'extensions') return extensionsPanel(box);
  } catch (e) { box.innerHTML = '<h2>加载失败</h2><pre class="box">' + escapeHtml(String(e)) + '</pre>'; }
}

/* v68.5 插件配置表单：按 configSchema 自动生成控件（Tier-0 的核心：不写前端也能扩展） */
function pluginFieldControl(key, spec, value) {
  const row = el('div'); row.style.cssText = 'margin:8px 0';
  const label = el('div', 'muted',
    (spec.title || key) + (spec.description ? ' — ' + spec.description : ''));
  row.appendChild(label);
  let input;
  if (Array.isArray(spec.enum) && spec.enum.length) {
    input = el('select', 'field');
    spec.enum.forEach(v => { const o = el('option', '', String(v)); o.value = String(v); input.appendChild(o); });
    const v = value !== undefined ? value : (spec.default !== undefined ? spec.default : spec.enum[0]);
    input.value = String(v);
  } else if (spec.type === 'boolean') {
    input = el('input'); input.type = 'checkbox';
    input.checked = !!(value !== undefined ? value : spec.default);
  } else if (spec.type === 'number' || spec.type === 'integer') {
    input = el('input', 'field'); input.type = 'number';
    input.value = Number(value !== undefined ? value : (spec.default !== undefined ? spec.default : 0));
  } else if (spec.type === 'array' || spec.type === 'object') {
    input = el('textarea', 'field'); input.rows = 2;
    const base = value !== undefined ? value : (spec.default !== undefined ? spec.default : (spec.type === 'array' ? [] : {}));
    input.value = JSON.stringify(base, null, 0);
  } else {
    input = el('input', 'field');
    input.value = String(value !== undefined ? value : (spec.default !== undefined ? spec.default : ''));
  }
  input.dataset.key = key;
  input.dataset.kind = spec.type || 'string';
  row.appendChild(input);
  return row;
}
function pluginConfigForm(plugin) {
  const form = el('div');
  const props = (plugin.configSchema && plugin.configSchema.properties) || {};
  const current = plugin.config || plugin.defaults || {};
  const keys = Object.keys(props);
  if (!keys.length) { form.appendChild(el('div', 'muted', '这个插件没有可配置项')); return form; }
  keys.forEach(key => form.appendChild(pluginFieldControl(key, props[key] || {}, current[key])));
  const save = el('button', 'primary', '保存配置');
  const status = el('div', 'muted');
  save.onclick = async () => {
    const config = {};
    form.querySelectorAll('[data-key]').forEach(inp => {
      const k = inp.dataset.key, kind = inp.dataset.kind;
      if (kind === 'boolean') config[k] = !!inp.checked;
      else if (kind === 'number' || kind === 'integer') config[k] = Number(inp.value);
      else if (kind === 'array' || kind === 'object') {
        try { config[k] = JSON.parse(inp.value || (kind === 'array' ? '[]' : '{}')); }
        catch (e) { status.textContent = 'JSON 格式错误：' + k; return; }
      } else config[k] = inp.value;
    });
    try {
      const resp = await fetch('/api/plugin/config', {
        method: 'POST', headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({id: plugin.id, config}),
      });
      const d = await resp.json();
      status.textContent = d.ok
        ? '已保存 ✅（output/plugin-config/' + plugin.id + '.json）'
        : ('保存失败：' + (d.error || resp.status));
    } catch (e) { status.textContent = '保存失败：' + e; }
  };
  form.appendChild(save);
  form.appendChild(status);
  return form;
}

/* v68.4 扩展面板：用量 / 模型目录 / Tier-0 插件 / 升级校验 / 外部 CLI（ACP） */
async function extensionsPanel(box) {
  box.innerHTML = '<h2>扩展</h2>';
  const bar = el('div', 'toolbar');
  const refresh = el('button', 'primary', '刷新');
  const verify = el('button', 'ghost', '校验升级包');
  bar.appendChild(refresh); bar.appendChild(verify); box.appendChild(bar);
  const out = el('div'); box.appendChild(out);
  const fetchJson = async (url) => {
    try { return await (await fetch(url)).json(); } catch (e) { return {ok: false, error: String(e)}; }
  };
  const render = async () => {
    out.innerHTML = '<div class="muted">加载中…</div>';
    const [usage, catalog, plugins, upgrade, acp] = await Promise.all([
      fetchJson('/api/usage'), fetchJson('/api/model/catalog'), fetchJson('/api/plugins'),
      fetchJson('/api/upgrade/verify'), fetchJson('/api/acp/probe'),
    ]);
    const u = (usage && usage.last_turn) || {};
    const models = (catalog && catalog.models) || [];
    const ps = (plugins && plugins.plugins) || [];
    const acpClients = (acp && acp.clients) || [];
    let html = '';
    html += '<h3>用量</h3><pre class="box">' +
      '轮数：' + (usage.turns || 0) + '；输入 tokens：' + ((usage.prompt_tokens || 0).toLocaleString()) +
      '；输出 tokens：' + ((usage.completion_tokens || 0).toLocaleString()) + '\n' +
      '上下文占用：' + Number(u.context_pct || usage.context_pct || 0).toFixed(1) + '%\n' +
      '上一轮结束：' + escapeHtml(u.end_reason || '-') + '（' + escapeHtml(u.end_label || '') + '）' +
      (u.end_abnormal ? ' ⚠' : '') + (u.hint ? '\n下一步：' + escapeHtml(u.hint) : '') + '</pre>';
    html += '<h3>模型目录（' + (catalog.count || 0) + '）</h3>';
    html += models.length ? '<div class="list">' + models.slice(0, 30).map(m =>
      '<div class="card-mini"><div class="t">' + escapeHtml(m.id) + (m.current ? ' · 当前' : '') + '</div><div class="m">' +
      '上下文 ' + (m.context_window || '未知') + ' tokens；价格 ' + escapeHtml(m.pricing || '未知') +
      '（来源：' + escapeHtml(m.source || '') + '）</div></div>').join('') + '</div>'
      : '<div class="muted">没有模型目录信息</div>';
    html += '<h3>Tier-0 声明式插件（' + (plugins.count || 0) + '）</h3>';
    html += ps.length ? '<div class="list">' + ps.map(p =>
      '<div class="card-mini"><div class="t">' + escapeHtml(p.name || p.id) + ' · v' + escapeHtml(p.version || '') + '</div><div class="m">' +
      escapeHtml(p.description || '') + '<br>扩展点：' + escapeHtml(Object.keys(p.contributes || {}).join('、') || '无') +
      '；权限：' + escapeHtml((p.permissions || []).join('、') || '无') + '</div>' +
      '<button class="ghost" data-plugin-config="' + escapeHtml(p.id) + '">配置</button></div>').join('') + '</div>'
      : '<div class="muted">plugins/ 目录下没有 plugin.json（Tier-0 只允许声明式配置，不允许可执行代码）</div>';
    const up = (upgrade && upgrade.report) || {};
    html += '<h3>升级包校验</h3><pre class="box">' +
      (upgrade.ok ? ('通过 ✅ 版本 ' + escapeHtml(up.version || '未标注') + '；校验文件 ' + (up.checked || 0))
        : ('未通过 ❌ ' + escapeHtml(upgrade.error || '') +
           (up.checked ? ('\n缺失 ' + ((up.missing || []).length) + '；被改 ' + ((up.changed || []).length) +
             '；多余 ' + ((up.extra || []).length)) : ''))) + '</pre>';
    html += '<h3>外部 Agent CLI（ACP）</h3><pre class="box">' +
      '协议：' + escapeHtml(acp.protocol || 'acp/stdio-jsonrpc') + '；已安装：' +
      escapeHtml((acp.available || []).join('、') || '（未探测到）') + '\n' +
      ((acp.clients || []).map(c => '  ' + c.name + (c.available ? ' ✅ ' + (c.path || '') : ' ❌ 未安装')).join('\n')) +
      '\n注：' + escapeHtml(acp.note || '') + '</pre>';
    out.innerHTML = html;
    /* v68.5 绑定每个插件的「配置」按钮：按 configSchema 展开可编辑表单 */
    out.querySelectorAll('[data-plugin-config]').forEach(btn => {
      btn.onclick = () => {
        const plugin = ps.find(p => p.id === btn.dataset.pluginConfig);
        if (!plugin) return;
        const card = btn.parentNode;
        let host = card.querySelector('.plugin-form');
        if (host) { host.remove(); return; }
        host = el('div', 'plugin-form');
        host.appendChild(pluginConfigForm(plugin));
        card.appendChild(host);
      };
    });
  };
  refresh.onclick = render;
  verify.onclick = async () => {
    verify.disabled = true;
    try { await fetch('/api/upgrade/verify?refresh=1'); await render(); } finally { verify.disabled = false; }
  };
  await render();
}

async function queuePanel(box) {
  extraPanelShell(box, '后台任务队列', '<div class="muted">排队任务在当前对话空闲后自动串行执行。</div>');
  const ta = el('textarea', 'field'); ta.rows = 3; ta.style.cssText = 'width:100%;margin:10px 0';
  ta.placeholder = '加入队列的任务，例如：读 output/report.pdf 并总结';
  const add = el('button', 'primary', '加入队列');
  const clear = el('button', 'ghost', '清空已完成');
  const refresh = el('button', 'ghost', '刷新');
  const bar = el('div', 'toolbar');
  const out = el('div');
  [add, clear, refresh].forEach(b => bar.appendChild(b));
  box.appendChild(ta); box.appendChild(bar); box.appendChild(out);
  const render = (items) => {
    if (!items.length) { out.innerHTML = '<div class="muted">队列是空的</div>'; return; }
    out.innerHTML = items.map(i =>
      '<div class="card-mini"><div class="t">[' + i.status + '] ' + escapeHtml((i.task || '').slice(0, 80)) +
      '</div><div class="m">' + escapeHtml(i.result || i.error || '') + '</div></div>').join('');
  };
  const pull = async () => {
    const d = await (await fetch('/api/queue')).json();
    render(d.items || []);
  };
  add.onclick = async () => {
    const d = await (await fetch('/api/queue', {method:'POST', headers:{'Content-Type':'application/json'}, body: JSON.stringify({task: ta.value})})).json();
    if (!d.ok) statusEl.textContent = '加入失败：' + (d.error || '');
    ta.value = ''; render(d.items || []);
  };
  clear.onclick = async () => {
    const d = await (await fetch('/api/queue', {method:'POST', headers:{'Content-Type':'application/json'}, body: JSON.stringify({action: 'clear'})})).json();
    render(d.items || []);
  };
  refresh.onclick = pull;
  await pull();
  const timer = setInterval(async () => {
    if ($('viewTitle').textContent !== '队列') { clearInterval(timer); return; }
    await pull();
  }, 3000);
}

async function templatesPanel(box) {
  extraPanelShell(box, '常用任务模板', '<div class="muted">点击模板填入输入框；也可以保存当前需求为模板。</div>');
  const name = el('input', 'field'); name.placeholder = '模板名';
  const promptInput = el('textarea', 'field'); promptInput.rows = 3; promptInput.style.cssText = 'width:100%;margin:8px 0';
  promptInput.placeholder = '任务内容，例如：读 output/舆情.pdf，按 5 个维度总结';
  const save = el('button', 'primary', '保存为模板');
  const out = el('div');
  box.appendChild(name); box.appendChild(promptInput); box.appendChild(save); box.appendChild(out);
  const render = (items) => {
    out.innerHTML = '';
    (items || []).forEach(t => {
      const card = el('div', 'card-mini');
      card.appendChild(el('div', 't', '📋 ' + t.name));
      card.appendChild(el('div', 'm', (t.prompt || '').slice(0, 120)));
      const use = el('button', 'ghost', '填入输入框');
      use.onclick = () => { switchView('chat'); input.value = t.prompt || ''; autoResize(); input.focus(); };
      const del = el('button', 'ghost', '删除');
      del.onclick = async () => {
        await fetch('/api/templates', {method:'POST', headers:{'Content-Type':'application/json'}, body: JSON.stringify({action:'delete', name: t.name})});
        pull();
      };
      const row = el('div', 'toolbar'); row.appendChild(use); row.appendChild(del);
      card.appendChild(row);
      out.appendChild(card);
    });
  };
  const pull = async () => {
    const d = await (await fetch('/api/templates')).json();
    render(d.templates || []);
  };
  save.onclick = async () => {
    const d = await (await fetch('/api/templates', {method:'POST', headers:{'Content-Type':'application/json'}, body: JSON.stringify({name: name.value, prompt: promptInput.value})})).json();
    if (!d.ok) statusEl.textContent = '保存失败：' + (d.error || '');
    render(d.templates || []);
  };
  await pull();
}

async function docsPanel(box) {
  extraPanelShell(box, '内网资料检索', '<div class="muted">按关键词扫工作区文本文件（md/txt/py/csv/json…），带出处；不依赖向量库。</div>');
  const bar = el('div', 'toolbar'); bar.style.marginTop = '10px';
  const q = el('input', 'field'); q.placeholder = '关键词，例如 舆情 或者 数据底座'; q.style.flex = '1';
  const go = el('button', 'primary', '检索');
  bar.appendChild(q); bar.appendChild(go);
  const out = el('div');
  box.appendChild(bar); box.appendChild(out);
  const doSearch = async () => {
    const d = await (await fetch('/api/docs/search?q=' + encodeURIComponent(q.value))).json();
    out.innerHTML = '';
    if (!(d.hits || []).length) { out.innerHTML = '<div class="muted">没有命中</div>'; return; }
    (d.hits || []).forEach(h => {
      const card = el('div', 'card-mini');
      card.appendChild(el('div', 't', h.file + ':' + h.line));
      card.appendChild(el('div', 'm', h.snippet || ''));
      const row = el('div', 'toolbar');
      const pv = el('button', 'ghost', '预览');
      pv.onclick = () => openPreview(h.file);
      const ask = el('button', 'ghost', '基于这些文件追问');
      ask.onclick = () => {
        switchView('chat');
        input.value = '请参考文件 ' + h.file + '（第 ' + h.line + ' 行附近）回答：';
        autoResize(); input.focus();
      };
      row.appendChild(pv); row.appendChild(ask);
      card.appendChild(row);
      out.appendChild(card);
    });
    statusEl.textContent = '命中 ' + (d.hits || []).length + ' 处';
  };
  go.onclick = doSearch;
  q.addEventListener('keydown', e => { if (e.key === 'Enter') doSearch(); });
  q.focus();
}

async function resultsPanel(box) {
  extraPanelShell(box, '结果归档 + 版本对比', '<div class="muted">把当前回答存成结果文件，可勾选两份做 diff。</div>');
  const name = el('input', 'field'); name.placeholder = '结果名，例如 舆情日报-20261201';
  const save = el('button', 'primary', '保存当前回答');
  const bar = el('div', 'toolbar'); bar.style.marginTop = '10px';
  bar.appendChild(name); bar.appendChild(save);
  const list = el('div');
  const diff = el('pre', 'box', '');
  box.appendChild(bar); box.appendChild(list); box.appendChild(diff);
  let selected = [];
  const pull = async () => {
    const d = await (await fetch('/api/results')).json();
    list.innerHTML = '';
    (d.results || []).forEach(r => {
      const row = el('div', 'result-row card-mini');
      const cb = el('input'); cb.type = 'checkbox';
      cb.onchange = () => {
        if (cb.checked) selected.push(r.file); else selected = selected.filter(x => x !== r.file);
        if (selected.length > 2) { cb.checked = false; selected = selected.filter(x => x !== r.file); statusEl.textContent = '最多选两份'; }
      };
      row.appendChild(cb);
      const info = el('div'); info.style.flex = '1';
      info.appendChild(el('div', 't', r.name));
      info.appendChild(el('div', 'm', r.created + ' · ' + r.chars + ' 字符 · ' + r.file));
      row.appendChild(info);
      list.appendChild(row);
    });
    if (!(d.results || []).length) list.innerHTML = '<div class="muted">还没有归档结果</div>';
    selected = [];
  };
  save.onclick = async () => {
    const d = await (await fetch('/api/results', {method:'POST', headers:{'Content-Type':'application/json'}, body: JSON.stringify({name: name.value || '任务结果', from_last: true})})).json();
    if (!d.ok) statusEl.textContent = '保存失败：' + (d.error || '');
    else { statusEl.textContent = '已保存：' + d.file; pull(); }
  };
  const cmp = el('button', 'ghost', '对比勾选的两份');
  cmp.onclick = async () => {
    if (selected.length !== 2) { diff.textContent = '请勾选两份结果'; return; }
    const d = await (await fetch('/api/results/diff?a=' + encodeURIComponent(selected[0]) + '&b=' + encodeURIComponent(selected[1]))).json();
    diff.textContent = d.ok ? d.diff : ('对比失败：' + (d.error || ''));
  };
  box.appendChild(cmp);
  await pull();
}

async function schedulePanel(box) {
  extraPanelShell(box, '定时任务', '<div class="muted">到点自动执行（后台串行，不打断当前对话）；结果存 output/scheduled/。</div>');
  const promptInput = el('textarea', 'field'); promptInput.rows = 3; promptInput.style.cssText = 'width:100%;margin:10px 0';
  promptInput.placeholder = '每天要跑的任务，例如：读取 output/舆情.xlsx，生成当日舆情简报';
  const mins = el('input', 'field'); mins.placeholder = '间隔分钟，例如 1440=每天'; mins.style.width = '220px';
  const add = el('button', 'primary', '新增定时任务');
  const bar = el('div', 'toolbar'); bar.appendChild(mins); bar.appendChild(add);
  const list = el('div');
  box.appendChild(promptInput); box.appendChild(bar); box.appendChild(list);
  const pull = async () => {
    const d = await (await fetch('/api/schedule')).json();
    list.innerHTML = '';
    (d.jobs || []).forEach(j => {
      const card = el('div', 'card-mini');
      card.appendChild(el('div', 't', (j.enabled ? '⏰ ' : '⏸ ') + (j.prompt || '').slice(0, 80)));
      card.appendChild(el('div', 'm', '每 ' + j.every_minutes + ' 分钟 · 上次：' +
        (j.last_run ? new Date(j.last_run * 1000).toLocaleString() : '还没跑') +
        ' · 下次：' + new Date(j.next_run * 1000).toLocaleString()));
      if (j.last_result) card.appendChild(el('div', 'm', '结果：' + String(j.last_result).slice(0, 200)));
      const row = el('div', 'toolbar');
      const tg = el('button', 'ghost', j.enabled ? '暂停' : '启用');
      tg.onclick = async () => {
        await fetch('/api/schedule', {method:'POST', headers:{'Content-Type':'application/json'}, body: JSON.stringify({action:'toggle', id: j.id})});
        pull();
      };
      const del = el('button', 'ghost', '删除');
      del.onclick = async () => {
        await fetch('/api/schedule', {method:'POST', headers:{'Content-Type':'application/json'}, body: JSON.stringify({action:'delete', id: j.id})});
        pull();
      };
      row.appendChild(tg); row.appendChild(del);
      card.appendChild(row);
      list.appendChild(card);
    });
    if (!(d.jobs || []).length) list.innerHTML = '<div class="muted">还没有定时任务</div>';
  };
  add.onclick = async () => {
    const d = await (await fetch('/api/schedule', {method:'POST', headers:{'Content-Type':'application/json'}, body: JSON.stringify({prompt: promptInput.value, every_minutes: Number(mins.value) || 60})})).json();
    if (!d.ok) statusEl.textContent = '新增失败：' + (d.error || '');
    promptInput.value = ''; pull();
  };
  await pull();
}

async function archivePanel(box) {
  extraPanelShell(box, '会话归档 / 批量清理 / 导入导出', '');
  const bar = el('div', 'toolbar');
  const cleanup = el('button', 'ghost danger', '清理全部归档会话');
  const exportBtn = el('button', 'ghost', '导出当前会话(JSON)');
  const importBtn = el('button', 'ghost', '导入会话(JSON)');
  const importFile = el('input'); importFile.type = 'file'; importFile.accept = '.json'; importFile.className = 'hidden';
  bar.appendChild(cleanup); bar.appendChild(exportBtn); bar.appendChild(importBtn);
  const list = el('div'); list.style.marginTop = '12px';
  box.appendChild(bar); box.appendChild(importFile); box.appendChild(list);
  const pull = async () => {
    const d = await (await fetch('/api/sessions?archived=1&limit=100')).json();
    list.innerHTML = '';
    (d.sessions || []).forEach(s => {
      const card = el('div', 'card-mini');
      card.appendChild(el('div', 't', (s.title || s.id) + ' <span class="pill off">归档</span>'));
      card.appendChild(el('div', 'm', s.id + ' · ' + (s.turns || 0) + ' 轮 · ' + (s.updated_at || '')));
      const row = el('div', 'toolbar');
      const restore = el('button', 'ghost', '恢复');
      restore.onclick = async () => {
        await fetch('/api/session/archive', {method:'POST', headers:{'Content-Type':'application/json'}, body: JSON.stringify({id: s.id, archived: false})});
        pull(); loadSessions();
      };
      const del = el('button', 'ghost danger', '删除');
      del.onclick = async () => {
        if (!confirm('彻底删除归档会话？')) return;
        await fetch('/api/session/delete', {method:'POST', headers:{'Content-Type':'application/json'}, body: JSON.stringify({id: s.id})});
        pull();
      };
      row.appendChild(restore); row.appendChild(del);
      card.appendChild(row);
      list.appendChild(card);
    });
    if (!(d.sessions || []).length) list.innerHTML = '<div class="muted">没有归档会话</div>';
  };
  cleanup.onclick = async () => {
    if (!confirm('删除所有归档会话？不可恢复。')) return;
    const d = await (await fetch('/api/sessions/cleanup', {method:'POST', headers:{'Content-Type':'application/json'}, body: JSON.stringify({archived_only: true})})).json();
    statusEl.textContent = '已清理 ' + (d.count || 0) + ' 个归档会话'; pull();
  };
  exportBtn.onclick = async () => {
    const d = await (await fetch('/api/session/export?format=json')).json();
    if (!d.ok) return;
    const blob = new Blob([JSON.stringify(d.session, null, 1)], {type:'application/json'});
    const a = document.createElement('a');
    a.href = URL.createObjectURL(blob); a.download = 'what-session-' + d.session.id + '.json'; a.click();
    setTimeout(() => URL.revokeObjectURL(a.href), 2000);
  };
  importBtn.onclick = () => importFile.click();
  importFile.onchange = async () => {
    const file = importFile.files[0]; if (!file) return;
    const text = await file.text();
    try {
      const payload = JSON.parse(text);
      const d = await (await fetch('/api/session/import', {method:'POST', headers:{'Content-Type':'application/json'}, body: JSON.stringify({session: payload})})).json();
      statusEl.textContent = d.ok ? ('已导入：' + d.session_id) : ('导入失败：' + (d.error || ''));
      loadSessions();
    } catch (e) { statusEl.textContent = 'JSON 解析失败：' + e; }
    importFile.value = '';
  };
  await pull();
}

/* 打开所在文件夹（资源管理器定位到文件） */
async function openFolder(path) {
  try {
    const r = await fetch('/api/open-folder', {method:'POST', headers:{'Content-Type':'application/json'}, body: JSON.stringify({path})});
    const d = await r.json().catch(() => ({ok:false, error:'HTTP ' + r.status}));
    if (statusEl) statusEl.textContent = d.ok ? ('已打开：' + d.path) : ('打开失败：' + (d.error || ''));
    return d;
  } catch (e) {
    if (statusEl) statusEl.textContent = '打开失败：' + e;
    return {ok: false};
  }
}

/* 文件预览 */
async function openPreview(path) {
  const d = await (await fetch('/api/file/preview?path=' + encodeURIComponent(path))).json();
  let modal = $('previewModal');
  if (!modal) {
    document.body.insertAdjacentHTML('beforeend',
      '<div class="modal hidden" id="previewModal" style="width:min(900px,94vw);max-height:88vh;overflow:auto">' +
      '<h3 id="pvTitle">文件预览</h3><div id="pvBody"></div>' +
      '<div class="row" style="justify-content:flex-end;margin-top:12px"><button class="primary" id="pvClose">关闭</button></div></div>');
    modal = $('previewModal');
    $('pvClose').onclick = () => modal.classList.add('hidden');
  }
  modal.classList.remove('hidden');
  $('pvTitle').textContent = '文件预览：' + path;
  const body = $('pvBody');
  if (!d.ok) { body.innerHTML = '<pre class="box">' + escapeHtml(d.error || '预览失败') + '</pre>'; return; }
  if (d.kind === 'image') { body.innerHTML = '<img style="max-width:100%" src="' + d.data_url + '">'; return; }
  body.innerHTML = '<div class="muted">' + (d.size || 0) + ' 字节' + (d.clipped ? '（已截断）' : '') + '</div>' +
    '<pre class="box" style="max-height:60vh;overflow:auto">' + escapeHtml(d.text || '') + '</pre>';
}

/* 批量面板里追加 CSV 导入（挂到全局，loadPanel 之后调用） */
function attachBatchImport() {
  const box = $('panelBody');
  if (!box || $('viewTitle').textContent !== '批量') return;
  if ($('csvImport')) return;
  const bar = box.querySelector('.toolbar') || box;
  const btn = el('button', 'ghost', '从 CSV/TXT 导入任务');
  const file = el('input'); file.type = 'file'; file.accept = '.csv,.tsv,.txt'; file.className = 'hidden'; file.id = 'csvImport';
  bar.appendChild(btn); bar.appendChild(file);
  btn.onclick = () => file.click();
  file.onchange = async () => {
    const f = file.files[0]; if (!f) return;
    const text = await f.text();
    const lines = text.split(/\r?\n/).map(s => s.trim()).filter(Boolean);
    let tasks = [];
    if (/\.csv$/i.test(f.name)) {
      tasks = lines.map(line => {
        const cells = line.split(',').map(c => c.replace(/^"|"$/g, '').trim());
        return cells.sort((a, b) => b.length - a.length)[0];
      }).filter(Boolean);
    } else {
      tasks = lines;
    }
    const ta = box.querySelector('textarea');
    if (ta) ta.value = tasks.join('\n');
    statusEl.textContent = '已导入 ' + tasks.length + ' 条任务';
    file.value = '';
  };
}
const _switchView = switchView;
switchView = function (name) {
  _switchView(name);
  if (name === 'batch') setTimeout(attachBatchImport, 50);
};

/* 结果/资料面板里的预览与表格渲染已就绪 */

/* ---------------- 思考模式开关 ---------------- */
function updateThinkingBtn() {
  const btn = $('btnThink');
  if (!btn) return;
  const mode = localStorage.getItem('ds-thinking') || 'auto';
  btn.textContent = mode === 'auto' ? '💭 思考:自动' : (mode === 'on' ? '💭 思考:开' : '💭 思考:关');
  btn.classList.toggle('on', mode === 'on');
  btn.classList.toggle('off', mode === 'off');
}
(function addThinkBtn() {
  const btn = document.createElement('button');
  btn.className = 'ghost thinking-btn';
  btn.id = 'btnThink';
  btn.title = '切换思考模式：自动 → 开 → 关';
  const modelBtn = $('btnModel');
  modelBtn.parentNode.insertBefore(btn, modelBtn);
  btn.onclick = async () => {
    const order = ['auto', 'on', 'off'];
    const current = localStorage.getItem('ds-thinking') || 'auto';
    const next = order[(order.indexOf(current) + 1) % order.length];
    localStorage.setItem('ds-thinking', next);
    updateThinkingBtn();
    const value = next === 'auto' ? null : next === 'on';
    const d = await (await fetch('/api/model/params/set', {method:'POST', headers:{'Content-Type':'application/json'}, body: JSON.stringify({enable_thinking: value})})).json();
    statusEl.textContent = d.ok ? ('思考模式：' + (next === 'auto' ? '自动' : next === 'on' ? '开' : '关')) : ('设置失败：' + (d.error || ''));
  };
})();

/* ---------------- v28 功能 ---------------- */
function updateHealth(h) {
  const dot = $('healthDot');
  if (!dot) return;
  const ok = h && h.ok === true;
  const bad = h && h.ok === false;
  dot.className = ok ? 'ok' : (bad ? 'bad' : '');
  dot.title = ok ? ('模型正常 · ' + h.latency_ms + 'ms') : (bad ? ('模型异常：' + (h.error || '')) : '模型状态未知');
}

function linkifyPaths(bubble) {
  if (!bubble) return;
  const walker = document.createTreeWalker(bubble, NodeFilter.SHOW_TEXT, null);
  const nodes = [];
  while (walker.nextNode()) nodes.push(walker.currentNode);
  nodes.forEach(node => {
    const text = node.nodeValue || '';
    if (/https?:\/\//.test(text)) return;
    const parent = node.parentElement;
    if (!parent || ['A','PRE','CODE','BUTTON'].includes(parent.tagName)) return;
    if (!extractPaths(text).length) return;
    const re = fileRe();
    const frag = document.createDocumentFragment();
    let last = 0, m;
    while ((m = re.exec(text))) {
      const clean = cleanPath(m[0]);
      if (!clean || clean.indexOf('://') >= 0) { continue; }
      frag.appendChild(document.createTextNode(text.slice(last, m.index)));
      const a = el('a', 'file-link', clean);
      a.title = '点击预览，右键到所在文件夹';
      a.onclick = () => openPreview(clean);
      a.oncontextmenu = (e) => { e.preventDefault(); openFolder(clean); };
      frag.appendChild(a);
      last = m.index + m[0].length;
    }
    frag.appendChild(document.createTextNode(text.slice(last)));
    node.parentNode.replaceChild(frag, node);
  });
}

function decorateTables(bubble) {
  if (!bubble) return;
  bubble.querySelectorAll('table').forEach(table => {
    if (table.dataset.save === '1') return;
    table.dataset.save = '1';
    const copyBtn = el('button', 'copy-table', '⧉ 复制表格（可直接粘贴 Excel）');
    copyBtn.onclick = async (e) => {
      e.stopPropagation();
      const rows = [...table.querySelectorAll('tr')].map(tr =>
        [...tr.querySelectorAll('th,td')].map(td => td.innerText.replace(/\s+/g, ' ').trim()));
      const tsv = rows.map(r => r.join('\t')).join('\n');
      try {
        if (navigator.clipboard && window.ClipboardItem) {
          const html = table.outerHTML;
          await navigator.clipboard.write([new ClipboardItem({
            'text/plain': new Blob([tsv], {type: 'text/plain'}),
            'text/html': new Blob([html], {type: 'text/html'}),
          })]);
        } else if (navigator.clipboard) {
          await navigator.clipboard.writeText(tsv);
        } else {
          throw new Error('no clipboard');
        }
        statusEl.textContent = '表格已复制，可直接粘贴到 Excel';
      } catch (err) {
        const ta = el('textarea'); ta.value = tsv; document.body.appendChild(ta);
        ta.select(); try { document.execCommand('copy'); statusEl.textContent = '表格已复制（TSV）'; }
        catch (e2) { statusEl.textContent = '复制失败，请手动选择表格'; }
        ta.remove();
      }
    };
    table.parentNode.insertBefore(copyBtn, table.nextSibling);
    const btn = el('button', 'table-save', '存为表格文件');
    btn.onclick = async (e) => {
      e.stopPropagation();
      const rows = [...table.querySelectorAll('tr')].map(tr =>
        [...tr.querySelectorAll('th,td')].map(td => td.innerText.trim()));
      const d = await (await fetch('/api/save/table', {method:'POST', headers:{'Content-Type':'application/json'}, body: JSON.stringify({name: '表格', rows})})).json();
      if (d.ok) {
        btn.textContent = '已保存：' + (d.xlsx || d.path);
        statusEl.textContent = '表格已存：' + (d.xlsx || d.path);
      } else btn.textContent = '保存失败';
    };
    table.parentNode.insertBefore(btn, table.nextSibling);
  });
}


async function backgroundPanel(box) {
  box.innerHTML = '<h2>任务面板</h2>';

  /* v69 并行任务：独立 Agent/会话，可同时跑多个，不占聊天上下文 */
  box.appendChild(el('h3', '', '并行任务（独立会话，可同时跑）'));
  const taskForm = el('div');
  taskForm.style.cssText = 'display:flex;gap:8px;margin:8px 0;align-items:flex-start';
  const taskInput = el('textarea', 'field');
  taskInput.rows = 2;
  taskInput.style.cssText = 'flex:1;min-height:52px';
  taskInput.placeholder = '派给后台并行跑的任务，例如：读 output/a.md 总结成 5 条要点';
  const taskStart = el('button', 'primary', '启动并行任务');
  taskForm.appendChild(taskInput);
  taskForm.appendChild(taskStart);
  box.appendChild(taskForm);
  const taskList = el('div');
  box.appendChild(taskList);

  /* v69 断点续跑：上次未完成的任务，一键从中断处继续 */
  box.appendChild(el('h3', '', '断点续跑（上次没做完的任务）'));
  const cpList = el('div');
  box.appendChild(cpList);

  /* 原有：切换会话后继续跑的后台会话 */
  box.appendChild(el('h3', '', '后台会话（切换后继续跑）'));
  const bgList = el('div');
  box.appendChild(bgList);

  /* 原有：本轮并行子任务 */
  box.appendChild(el('h3', '', '并行子任务（本轮）'));
  const subList = el('div');
  box.appendChild(subList);

  const openSession = async (sessionId) => {
    const r = await (await fetch('/api/tab/select', {method:'POST', headers:{'Content-Type':'application/json'}, body: JSON.stringify({id: sessionId})})).json();
    switchView('chat');
    if (r.ok) { await loadHistory(sessionId); loadInfo(); }
    else statusEl.textContent = '打开失败：' + (r.error || '');
  };

  const renderTasks = async () => {
    let d = {};
    try { d = await (await fetch('/api/task/list?limit=20')).json(); } catch (e) {}
    const items = d.tasks || [];
    taskList.innerHTML = '';
    if (!items.length) { taskList.appendChild(el('div', 'muted', '没有并行任务（上面输入任务即可后台并行执行）')); return; }
    items.forEach(task => {
      const row = el('div', 'bg-row');
      const left = el('div', 'grow');
      left.appendChild(el('div', 't', '[' + task.status + '] ' + (task.title || (task.instruction || '').slice(0, 60))));
      left.appendChild(el('div', 'm',
        (task.elapsed || 0) + 's · ' + (task.steps || 0) + ' 步 · ' + (task.tool_calls || 0) + ' 工具' +
        (task.session_id ? ' · ' + task.session_id : '') +
        (task.error ? ' · ' + String(task.error).slice(0, 80) : '')));
      row.appendChild(left);
      if (task.status === 'running' || task.status === 'cancelling') {
        const stop = el('button', 'ghost danger', task.status === 'cancelling' ? '取消中…' : '取消');
        stop.onclick = async () => {
          await fetch('/api/task/cancel', {method:'POST', headers:{'Content-Type':'application/json'}, body: JSON.stringify({id: task.id})});
          statusEl.textContent = '已请求取消并行任务…';
          await renderTasks();
        };
        row.appendChild(stop);
      } else {
        if (task.session_id) {
          const open = el('button', 'ghost', '打开会话');
          open.onclick = () => openSession(task.session_id);
          row.appendChild(open);
        }
        if (task.result) {
          const view = el('button', 'ghost', '结果');
          view.onclick = () => {
            const old = row.querySelector('pre');
            if (old) { old.remove(); return; }
            const pre = el('pre', 'box');
            pre.style.cssText = 'max-height:220px;overflow:auto;margin-top:4px';
            pre.textContent = task.result;
            row.appendChild(pre);
          };
          row.appendChild(view);
        }
      }
      taskList.appendChild(row);
    });
  };

  const renderCheckpoints = async () => {
    let d = {};
    try { d = await (await fetch('/api/checkpoints')).json(); } catch (e) {}
    const items = d.checkpoints || [];
    cpList.innerHTML = '';
    if (!items.length) {
      cpList.appendChild(el('div', 'muted', '没有未完成的断点（任务没做完时会自动存档）'));
      return;
    }
    items.forEach(cp => {
      const row = el('div', 'bg-row');
      const left = el('div', 'grow');
      left.appendChild(el('div', 't', cp.title || cp.session_id));
      left.appendChild(el('div', 'm',
        (cp.end_label || cp.end_reason || '未完成') + ' · 已完成 ' + (cp.steps || 0) + ' 步 · ' +
        (cp.updated_at || '') +
        (cp.pending_todos && cp.pending_todos.length ? ' · 待办 ' + cp.pending_todos.length : '')));
      row.appendChild(left);
      const cont = el('button', 'primary', '继续');
      cont.onclick = async () => {
        switchView('chat');
        await runChat({mode: 'resume', id: cp.id, auto_approve: autoApprove.checked}, '（从断点继续）');
        if (panelTimer) { clearTimeout(panelTimer); panelTimer = null; }
      };
      row.appendChild(cont);
      const del = el('button', 'ghost', '删除');
      del.onclick = async () => {
        await fetch('/api/checkpoint/delete', {method:'POST', headers:{'Content-Type':'application/json'}, body: JSON.stringify({id: cp.id})});
        statusEl.textContent = '已删除断点';
        await renderCheckpoints();
      };
      row.appendChild(del);
      cpList.appendChild(row);
    });
  };

  const renderBackground = async () => {
    let d = {};
    try { d = await (await fetch('/api/tab/background')).json(); } catch (e) {}
    const active = (d.items || []).filter(x => x.active);
    const done = (d.history || []);
    bgList.innerHTML = '';
    if (!active.length && !done.length) { bgList.appendChild(el('div', 'muted', '没有后台会话')); return; }
    [...active, ...done].slice(0, 12).forEach(item => {
      const row = el('div', 'bg-row');
      const left = el('div', 'grow');
      left.appendChild(el('div', 't', item.title || item.session_id));
      const stateText = item.active
        ? '运行中 · 已 ' + item.elapsed + 's'
        : ('已结束' + (item.error ? ' · 失败：' + item.error.slice(0, 60) : '') + ' · ' + (item.elapsed || 0) + 's');
      left.appendChild(el('div', 'm', stateText + ' · ' + item.session_id));
      row.appendChild(left);
      const open = el('button', 'ghost', '查看');
      open.onclick = () => openSession(item.session_id);
      row.appendChild(open);
      if (item.active && item.key) {
        const stop = el('button', 'ghost danger', '停止');
        stop.onclick = async () => {
          await fetch('/api/tab/background/stop', {method:'POST', headers:{'Content-Type':'application/json'}, body: JSON.stringify({key: item.key})});
          statusEl.textContent = '已请求停止后台任务…';
        };
        row.appendChild(stop);
      }
      bgList.appendChild(row);
    });
  };

  const renderSubagents = () => {
    subList.innerHTML = '';
    if (!subagentTasks.length) { subList.appendChild(el('div', 'muted', '本轮没有子任务')); return; }
    subagentTasks.forEach(task => {
      const row = el('div', 'bg-row');
      const left = el('div', 'grow');
      left.appendChild(el('div', 't', task.description));
      const mark = task.status === 'done' ? '✅ 完成' : (task.status === 'failed' ? '❌ 失败' : '⏳ 运行中');
      const extra = task.status === 'done' ? ' · ' + task.elapsed + 's · ' + (task.prompt || 0) + ' in / ' + (task.completion || 0) + ' out' : '';
      left.appendChild(el('div', 'm', mark + extra));
      row.appendChild(left);
      subList.appendChild(row);
    });
  };

  taskStart.onclick = async () => {
    const instruction = taskInput.value.trim();
    if (!instruction) return;
    const d = await (await fetch('/api/task/start', {
      method: 'POST', headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({instruction: instruction, title: instruction.slice(0, 40)}),
    })).json();
    if (d.ok) {
      taskInput.value = '';
      statusEl.textContent = '并行任务已启动：' + d.id;
      await renderTasks();
    } else {
      statusEl.textContent = '启动失败：' + (d.error || '');
    }
  };

  const refreshAll = async () => {
    await Promise.all([renderTasks(), renderCheckpoints(), renderBackground()]);
    renderSubagents();
  };
  await refreshAll();
  box.appendChild(el('div', 'muted', '每 3 秒自动刷新'));
  panelTimer = setTimeout(() => {
    if (!$('panelView').classList.contains('hidden')) refreshAll();
  }, 3000);
}

function toast(text, sessionId) {
  let box = document.getElementById('toastBox');
  if (!box) { box = el('div', 'toast'); box.id = 'toastBox'; document.body.appendChild(box); }
  const item = el('div', 'item', text);
  if (sessionId) item.onclick = async () => {
    const r = await (await fetch('/api/tab/select', {method:'POST', headers:{'Content-Type':'application/json'}, body: JSON.stringify({id: sessionId})})).json();
    switchView('chat');
    if (r.ok) { await loadHistory(sessionId); loadInfo(); }
    item.remove();
  };
  box.appendChild(item);
  setTimeout(() => item.remove(), 9000);
}

async function pollTasks() {
  try {
    const d = await (await fetch('/api/tab/background')).json();
    const active = d.active || 0;
    const chip = document.getElementById('bgChip');
    if (chip) {
      chip.textContent = '🛠 任务 ' + (active + subagentTasks.filter(x => x.status === 'running').length);
      chip.classList.toggle('bg-active', active > 0);
    }
    const n = await (await fetch('/api/notifications?after=' + notifySeq)).json();
    (n.items || []).forEach(item => {
      notifySeq = Math.max(notifySeq, item.id || 0);
      toast(item.text || '后台任务完成', item.session_id);
    });
  } catch (e) {}
}

function addSuggestions(turn, bubble, answer) {
  try {
    const text = answer || '';
    const ideas = [];
    if (bubble.querySelector('table')) ideas.push('把这个表格存成文件');
    if (/\.(pdf|docx?|xlsx?|md|txt)/i.test(text)) ideas.push('帮我预览/读一下提到的文件');
    if (/^\s*\d+[.、]/m.test(text)) ideas.push('展开第 1 点详细说说');
    ideas.push('用要点重新总结一遍', '还有哪些风险/需要注意的地方');
    const box = el('div', 'suggest');
    [...new Set(ideas)].slice(0, 3).forEach(q => {
      const b = el('button', '', '＋ ' + q);
      b.onclick = () => { switchView('chat'); input.value = q; autoResize(); send(); };
      box.appendChild(b);
    });
    turn.msg.appendChild(box);
  } catch (e) {}
}

/* 工作区切换 */
(async function initWorkspaceBtn() {
  const topbar = document.querySelector('.topbar');
  const wsBtn = document.createElement('button');
  wsBtn.className = 'ghost'; wsBtn.id = 'btnWorkspace'; wsBtn.textContent = '📁 工作区';
  const modelBtn = $('btnModel');
  modelBtn.parentNode.insertBefore(wsBtn, modelBtn);
  const undoBtn = document.createElement('button');
  undoBtn.className = 'ghost'; undoBtn.id = 'btnUndo'; undoBtn.textContent = '↩ 撤销写入';
  modelBtn.parentNode.insertBefore(undoBtn, wsBtn);
  const dot = document.createElement('span'); dot.id = 'healthDot';
  const chip = document.createElement('span'); chip.className = 'chip';
  chip.appendChild(dot); chip.appendChild(document.createTextNode(' 模型状态'));
  $('modelChip').after(chip);
  undoBtn.onclick = async () => {
    const st = await (await fetch('/api/undo/status')).json();
    if (!st.last) { statusEl.textContent = '没有可撤销的写入'; return; }
    if (!confirm('撤销这次写入？\\n' + st.last.path + '\\n（' + st.last.ts + '）')) return;
    const d = await (await fetch('/api/undo/last', {method:'POST'})).json();
    statusEl.textContent = d.ok ? ('已撤销：' + d.restored.path) : ('撤销失败：' + (d.error || ''));
    if (d.ok) loadHistory();
  };
  wsBtn.onclick = async () => {
    const st = await (await fetch('/api/workspace/status')).json();
    const path = prompt('切换工作区目录（绝对路径）：', st.workspace || '');
    if (!path) return;
    const d = await (await fetch('/api/workspace/switch', {method:'POST', headers:{'Content-Type':'application/json'}, body: JSON.stringify({path})})).json();
    if (!d.ok) { statusEl.textContent = '切换失败：' + (d.error || ''); return; }
    statusEl.textContent = '已切换，正在刷新…';
    location.reload();
  };
})();

/* 多文件合并摘要面板 */
async function filesPanel(box) {
  extraPanelShell(box, '文件 / 多文件合并摘要', '<div class="muted">勾选多个文件，一键让 AI 合并总结。</div>');
  const bar = el('div', 'toolbar'); bar.style.marginTop = '10px';
  const q = el('input', 'field'); q.placeholder = '搜索工作区文件…'; q.style.flex = '1';
  const go = el('button', 'ghost', '搜索');
  const run = el('button', 'primary', '合并摘要');
  bar.appendChild(q); bar.appendChild(go); bar.appendChild(run);
  const list = el('div');
  box.appendChild(bar); box.appendChild(list);
  let selected = [];
  const render = (files) => {
    list.innerHTML = '';
    (files || []).forEach(f => {
      const row = el('div', 'result-row card-mini');
      const cb = el('input'); cb.type = 'checkbox';
      cb.onchange = () => { selected = cb.checked ? selected.concat([f]) : selected.filter(x => x !== f); };
      row.appendChild(cb);
      const info = el('div'); info.style.flex = '1';
      info.appendChild(el('div', 't', f));
      row.appendChild(info);
      const pv = el('button', 'ghost', '预览');
      pv.onclick = () => openPreview(f);
      row.appendChild(pv);
      list.appendChild(row);
    });
    if (!(files || []).length) list.innerHTML = '<div class="muted">没有文件</div>';
  };
  const search = async () => {
    const d = await (await fetch('/api/files?q=' + encodeURIComponent(q.value))).json();
    render(d.files || []);
  };
  go.onclick = search;
  run.onclick = () => {
    if (!selected.length) { statusEl.textContent = '先勾选文件'; return; }
    switchView('chat');
    input.value = '请合并总结下面这些文件（按主题汇总要点、差异和结论）：\\n' + selected.map(x => '- ' + x).join('\\n');
    autoResize(); input.focus();
  };
  q.addEventListener('keydown', e => { if (e.key === 'Enter') search(); });
  await search();
}

/* 首次使用引导 */
function showTour() {
  if (localStorage.getItem('ds-tour-done')) return;
  if (new URLSearchParams(location.search).get('tour') === 'off') return;
  const steps = [
    ['① 先配模型', '右上角 ⚙ 模型：填内网地址 + Key（vLLM 填 EMPTY），点"获取模型列表"→"测试并应用"。'],
    ['② 直接问', '在底部输入框描述任务即可，Enter 发送；可以 @ 引用文件、粘贴图片。'],
    ['③ 功能面板', '左侧：会话/统计/搜索/记忆/模板/资料/队列/定时/结果/归档/文件。'],
    ['④ 快捷键', 'Ctrl+K 搜索、Ctrl+Enter 发送、Esc 停止、Ctrl+/ 帮助、Ctrl+F 会话内搜索。'],
    ['⑤ 安全', '默认自动允许写操作并留快照；误改可点"↩ 撤销写入"，审计在 audit.jsonl。'],
  ];
  let index = 0;
  const modal = document.createElement('div');
  modal.className = 'modal';
  modal.id = 'tourModal';
  document.body.appendChild(modal);
  const render = () => {
    const [title, body] = steps[index];
    modal.innerHTML = '<h3>' + title + '</h3><div class="step">' + body + '</div>' +
      '<div class="muted" style="margin-top:8px">' + (index + 1) + ' / ' + steps.length + '</div>' +
      '<div class="row" style="justify-content:flex-end;margin-top:14px">' +
      '<button class="ghost" id="tourSkip">跳过</button>' +
      '<button class="primary" id="tourNext">' + (index === steps.length - 1 ? '开始使用' : '下一步') + '</button></div>';
    $('tourSkip').onclick = () => { localStorage.setItem('ds-tour-done', '1'); modal.remove(); };
    $('tourNext').onclick = () => {
      if (index === steps.length - 1) { localStorage.setItem('ds-tour-done', '1'); modal.remove(); return; }
      index += 1; render();
    };
  };
  render();
}
showTour();

/* 附件草稿持久化 */
function persistAttach() {
  try {
    sessionStorage.setItem('ds-attach-' + (currentSession || 'default'),
      JSON.stringify({files: pendingFiles, images: pendingImages.slice(0, 2)}));
  } catch (e) {}
}
function restoreAttach() {
  try {
    const raw = sessionStorage.getItem('ds-attach-' + (currentSession || 'default'));
    if (!raw) return;
    const data = JSON.parse(raw);
    if (Array.isArray(data.files)) pendingFiles = data.files;
    if (Array.isArray(data.images) && pendingImages.length === 0) pendingImages = data.images;
    renderAttach();
  } catch (e) {}
}
const _renderAttach = renderAttach;
renderAttach = function () { _renderAttach(); persistAttach(); };
setTimeout(restoreAttach, 800);
loadAnchors();
initPresets();

/* ---------------- v30 ---------------- */
let anchorsCache = [];
async function loadAnchors() {
  const bar = $('anchorBar');
  if (!bar) return;
  try { const d = await (await fetch('/api/tab/anchors')).json(); anchorsCache = d.anchors || []; }
  catch (e) { anchorsCache = []; }
  bar.innerHTML = '';
  anchorsCache.forEach((a, i) => {
    const chip = el('span', 'anchor-chip', '📌 ' + (a.text || '').slice(0, 36));
    const x = el('button', 'x', '×');
    x.onclick = async () => { await fetch('/api/tab/anchors', {method:'POST', headers:{'Content-Type':'application/json'}, body: JSON.stringify({action:'delete', index:i})}); loadAnchors(); };
    chip.appendChild(x); bar.appendChild(chip);
  });
}
function addPinButton(msg, role, bubble) {
  const pin = el('button', 'pin-btn', '📌 钉住');
  pin.onclick = async (e) => {
    e.stopPropagation();
    const text = (bubble.innerText || '').trim();
    if (!text) return;
    const d = await (await fetch('/api/tab/anchors', {method:'POST', headers:{'Content-Type':'application/json'}, body: JSON.stringify({role, text})})).json();
    pin.textContent = d.ok ? '📌 已钉' : '📌';
    if (!d.ok) statusEl.textContent = '钉住失败：' + (d.error || '');
    loadAnchors();
  };
  msg.appendChild(pin);
}
async function sessionsPanel(box) {
  box.innerHTML = '<h2>全部历史会话</h2>';
  const bar = el('div', 'toolbar');
  const q = el('input', 'field'); q.placeholder = '按标题/ID 过滤…'; q.style.flex = '1';
  const refresh = el('button', 'ghost', '刷新');
  bar.appendChild(q); bar.appendChild(refresh);
  const list = el('div'); list.style.marginTop = '10px';
  box.appendChild(bar); box.appendChild(list);
  let all = [];
  const render = () => {
    const kw = (q.value || '').trim().toLowerCase();
    list.innerHTML = '';
    const items = all.filter(s => !kw || (s.title || '').toLowerCase().includes(kw) || s.id.toLowerCase().includes(kw));
    let last = '';
    if (!items.length) { list.innerHTML = '<div class="muted">没有匹配的会话</div>'; return; }
    items.forEach(s => {
      const group = sessionGroupOf(s.updated_at);
      if (group !== last) { last = group; list.appendChild(el('div', 'session-group', group)); }
      const card = el('div', 'card-mini');
      const t = el('div', 't', (s.pinned ? '📌 ' : '') + (s.title || s.id));
      const m = el('div', 'm', s.id + ' · ' + (s.turns || 0) + ' 轮 · ' + (s.updated_at || '').replace('T', ' ').slice(0, 16));
      card.appendChild(t); card.appendChild(m);
      const row = el('div', 'toolbar');
      const open = el('button', 'primary', '打开');
      open.onclick = async () => {
        statusEl.textContent = busy ? '当前任务继续在后台跑，正在切换会话…' : '正在切换会话…';
        streamEpoch += 1;
        abortTransport();   // 切会话：立刻中止旧事件通道（旧轮的补发/轮询不再占用）
        setBusy(false);
        const r = await fetch('/api/tab/select', {method:'POST', headers:{'Content-Type':'application/json'}, body: JSON.stringify({id: s.id})});
        const d = await r.json();
        if (d.ok) { switchView('chat'); await loadHistory(s.id); loadInfo(); }
        else statusEl.textContent = '打开失败：' + (d.error || '');
      };
      const pin = el('button', 'ghost', s.pinned ? '取消置顶' : '置顶');
      pin.onclick = async () => {
        await fetch('/api/session/pin', {method:'POST', headers:{'Content-Type':'application/json'}, body: JSON.stringify({id: s.id, pinned: !s.pinned})});
        loadAll();
      };
      const ren = el('button', 'ghost', '改名');
      ren.onclick = async () => {
        const title = prompt('会话标题：', s.title || '');
        if (title === null) return;
        await fetch('/api/session/rename', {method:'POST', headers:{'Content-Type':'application/json'}, body: JSON.stringify({id: s.id, title})});
        loadAll();
      };
      const arc = el('button', 'ghost', '归档');
      arc.onclick = async () => {
        await fetch('/api/session/archive', {method:'POST', headers:{'Content-Type':'application/json'}, body: JSON.stringify({id: s.id, archived: true})});
        loadAll(); loadSessions();
      };
      const sum = el('button', 'ghost', '摘要');
      sum.onclick = () => openPreview('output/summaries/session-' + s.id + '.md');
      row.appendChild(open); row.appendChild(pin); row.appendChild(ren); row.appendChild(arc); row.appendChild(sum);
      card.appendChild(row);
      list.appendChild(card);
    });
  };
  const loadAll = async () => {
    const d = await (await fetch('/api/sessions?limit=200')).json();
    all = d.sessions || [];
    render();
  };
  q.addEventListener('input', render);
  refresh.onclick = loadAll;
  await loadAll();
}

async function promptPanel(box) {
  box.innerHTML = '<h2>系统提示词（岗位规则）</h2><div class="muted">保存不同岗位的规则，激活后新会话生效（会重建 Agent）。</div>';
  const data = await (await fetch('/api/prompt')).json();
  const sel = el('select', 'field');
  (data.profiles || []).forEach(x => { const o = el('option', '', x.name); o.value = x.name; sel.appendChild(o); });
  sel.value = data.active || '';
  const bar = el('div', 'toolbar');
  const save = el('button', 'ghost', '保存/更新'), saveAs = el('button', 'ghost', '另存为'),
        del = el('button', 'ghost', '删除'), act = el('button', 'primary', '激活');
  [sel, save, saveAs, del, act].forEach(x => bar.appendChild(x));
  const ta = el('textarea', 'field');
  ta.style.cssText = 'width:100%;min-height:280px;margin-top:10px;font-family:Consolas,monospace';
  ta.value = data.content || '';
  const out = el('pre', 'box', '');
  const hist = el('div');
  box.appendChild(bar); box.appendChild(ta); box.appendChild(out);
  box.appendChild(el('h3', '', '历史版本（点恢复）')); box.appendChild(hist);
  const post = async (body) => await (await fetch('/api/prompt', {method:'POST', headers:{'Content-Type':'application/json'}, body: JSON.stringify(body)})).json();
  hist.innerHTML = '';
  (data.history || []).forEach((h, i) => {
    const row = el('div', 'card-mini');
    row.appendChild(el('div', 't', h.ts + ' · ' + h.name));
    const btn = el('button', 'ghost', '恢复');
    btn.onclick = async () => { const d = await post({action:'restore', index:i}); out.textContent = d.ok ? '已恢复，记得激活' : '失败'; };
    row.appendChild(btn); hist.appendChild(row);
  });
  if (!(data.history || []).length) hist.innerHTML = '<div class="muted">还没有历史版本</div>';
  const reload = () => promptPanel(box);
  save.onclick = async () => { const name = sel.value || prompt('配置名', '我的规则'); if (!name) return; const d = await post({action:'save', name, content:ta.value}); out.textContent = d.ok ? '已保存：' + name : ('失败：' + (d.error || '')); reload(); };
  saveAs.onclick = async () => { const name = prompt('新配置名', ''); if (!name) return; const d = await post({action:'save', name, content:ta.value}); out.textContent = d.ok ? '已保存' : '失败'; reload(); };
  del.onclick = async () => { if (!sel.value || !confirm('删除「' + sel.value + '」？')) return; await post({action:'delete', name:sel.value}); reload(); };
  act.onclick = async () => { if (!sel.value) return; const d = await post({action:'activate', name:sel.value}); if (d.ok) { statusEl.textContent = '已激活，刷新…'; setTimeout(() => location.reload(), 700); } else out.textContent = '失败：' + (d.error || ''); };
  sel.onchange = () => {
    const hit = (data.history || []).find(h => h.name === sel.value);
    ta.value = hit ? hit.content : (sel.value === (data.active || '') ? (data.content || '') : '');
  };
}
/* ---------------- 模型预设（v67：选中即应用 + 持久化 + 刷新保持） ---------------- */
function applyPresetToView(p) {
  if (!p) return;
  if ($('pTemp')) $('pTemp').value = p.temperature;
  if ($('pMaxTok')) $('pMaxTok').value = p.max_tokens;
  if ($('pSteps')) $('pSteps').value = p.max_steps;
  if ($('pThink')) $('pThink').value = (p.enable_thinking === null || p.enable_thinking === undefined) ? '' : (p.enable_thinking ? '1' : '0');
  syncThinkingFromInfo(p.enable_thinking);
}
function presetSummary(p) {
  const think = (p.enable_thinking === null || p.enable_thinking === undefined) ? '自动' : (p.enable_thinking ? '开' : '关');
  return 'temperature=' + p.temperature + '，max_tokens=' + p.max_tokens +
         '，max_steps=' + p.max_steps + '，思考=' + think;
}
async function refreshPresetSelect(sel) {
  const d = await (await fetch('/api/model/presets')).json();
  if (!d.ok) return;
  presetActive = d.active || '';
  sel.innerHTML = '';
  const head = el('option', '', '预设'); head.value = ''; sel.appendChild(head);
  Object.keys(d.presets || {}).sort().forEach(name => {
    const option = el('option', '', name); option.value = name; sel.appendChild(option);
  });
  sel.value = presetActive;
  sel.title = '模型预设：选中即应用并写入 .env（刷新/重启后保持）' +
    (presetActive ? '\n当前：' + presetActive + '（' + presetSummary(d.params || {}) + '）' : '');
  return d;
}
async function initPresets() {
  try {
    const anchor = $('btnThink') || $('btnModel');
    if (!anchor) return;
    let sel = $('presetSelect');
    if (!sel) {
      sel = document.createElement('select');
      sel.className = 'field'; sel.id = 'presetSelect';
      sel.style.maxWidth = '96px';
      anchor.parentNode.insertBefore(sel, anchor);
    }
    await refreshPresetSelect(sel);
    sel.onchange = async () => {
      const name = sel.value;
      if (!name) return;
      statusEl.textContent = '正在应用预设：' + name + '…';
      try {
        const r = await (await fetch('/api/model/presets', {
          method: 'POST', headers: {'Content-Type': 'application/json'},
          body: JSON.stringify({action: 'apply', name})
        })).json();
        if (!r.ok) {
          statusEl.textContent = '应用预设失败：' + (r.error || '');
          sel.value = presetActive;
          return;
        }
        presetActive = r.applied || name;
        sel.value = presetActive;
        await refreshPresetSelect(sel);
        applyPresetToView(r.params || {});
        statusEl.textContent = '已应用预设：' + presetActive + '（' + presetSummary(r.params || {}) + '）' +
          (r.persisted ? '；已写入 .env，刷新/重启后保持' : '；写入 .env 失败，仅本次生效');
        loadInfo();
      } catch (e) {
        statusEl.textContent = '应用预设失败：' + e;
        sel.value = presetActive;
      }
    };
    // 「存为预设」：把当前运行参数保存成命名预设
    if (!$('btnPresetSave')) {
      const saveBtn = document.createElement('button');
      saveBtn.className = 'ghost'; saveBtn.id = 'btnPresetSave'; saveBtn.textContent = '存为预设';
      saveBtn.title = '把当前运行参数（temperature/max_tokens/max_steps/思考）保存成一个预设';
      saveBtn.onclick = async () => {
        const name = prompt('预设名称（例如：我的常用）', presetActive || '我的预设');
        if (!name) return;
        const values = {
          temperature: parseFloat($('pTemp') ? $('pTemp').value : info.temperature),
          max_tokens: parseInt($('pMaxTok') ? $('pMaxTok').value : info.max_tokens, 10),
          max_steps: parseInt($('pSteps') ? $('pSteps').value : info.max_steps, 10),
          enable_thinking: (function () {
            const v = $('pThink') ? $('pThink').value : '';
            if (v === '1') return true;
            if (v === '0') return false;
            return (typeof info !== 'undefined' && info && info.thinking !== undefined) ? info.thinking : null;
          })()
        };
        const r = await (await fetch('/api/model/presets', {
          method: 'POST', headers: {'Content-Type': 'application/json'},
          body: JSON.stringify({action: 'save', name, params: values})
        })).json();
        if (!r.ok) { statusEl.textContent = '保存预设失败：' + (r.error || ''); return; }
        await refreshPresetSelect(sel);
        statusEl.textContent = '已保存预设：' + r.saved + '（选中下拉框即可应用）';
      };
      anchor.parentNode.insertBefore(saveBtn, anchor);
    }
  } catch (e) {}
}

/* ---------------- 主题 ---------------- */
function applyTheme(theme) {
  const light = theme !== 'dark';
  document.body.classList.toggle('light', light);
  localStorage.setItem('ds-theme', light ? 'light' : 'dark');
  $('btnTheme').textContent = light ? '🌙' : '☀️';
  $('btnTheme').title = light ? '切换深色' : '切换浅色';
}
applyTheme(localStorage.getItem('ds-theme') || 'light');
$('btnTheme').onclick = () => applyTheme(document.body.classList.contains('light') ? 'dark' : 'light');

/* v68.6 左右宽度可拖拽（侧栏 vs 聊天区），宽度存 localStorage，双击复位 */
(function setupSplitter() {
  const side = document.getElementById('sidebar');
  const splitter = document.getElementById('splitter');
  if (!side || !splitter) return;
  const MIN = 180, MAX = 620, DEFAULT = 252;
  const apply = (width) => {
    const w = Math.max(MIN, Math.min(MAX, Math.round(width)));
    side.style.width = w + 'px';
    side.style.flexBasis = w + 'px';
    try { localStorage.setItem('ds-sidebar-w', String(w)); } catch (e) {}
  };
  try {
    const saved = parseInt(localStorage.getItem('ds-sidebar-w') || '', 10);
    if (saved >= MIN && saved <= MAX) apply(saved);
  } catch (e) {}
  let dragging = false;
  const start = () => {
    dragging = true;
    splitter.classList.add('dragging');
    document.body.style.userSelect = 'none';
    document.body.style.cursor = 'col-resize';
  };
  const stop = () => {
    if (!dragging) return;
    dragging = false;
    splitter.classList.remove('dragging');
    document.body.style.userSelect = '';
    document.body.style.cursor = '';
  };
  splitter.addEventListener('mousedown', (e) => { e.preventDefault(); start(); });
  window.addEventListener('mousemove', (e) => {
    if (!dragging) return;
    apply(e.clientX);
  });
  window.addEventListener('mouseup', stop);
  splitter.addEventListener('touchstart', (e) => { e.preventDefault(); start(); }, {passive: false});
  window.addEventListener('touchmove', (e) => {
    if (!dragging || !e.touches || !e.touches[0]) return;
    apply(e.touches[0].clientX);
  }, {passive: true});
  window.addEventListener('touchend', stop);
  splitter.addEventListener('dblclick', () => apply(DEFAULT));
})();

/* v68.7 聊天区宽度：默认 1100px（原来 720px 太窄，宽屏浪费），点击循环调整并记忆 */
(function setupChatWidth() {
  const btn = document.getElementById('btnChatWidth');
  if (!btn) return;
  const steps = ['100%', 1800, 1500, 1200];
  let idx = 0;
  try {
    const saved = localStorage.getItem('ds-chat-w');
    const found = steps.findIndex((item) => String(item) === saved);
    if (found >= 0) idx = found;
  } catch (e) {}
  const label = (value) => String(value).endsWith('%') ? '全宽' : String(value);
  const apply = (i) => {
    idx = ((i % steps.length) + steps.length) % steps.length;
    const value = steps[idx];
    const cssValue = String(value).endsWith('%') ? value : value + 'px';
    document.documentElement.style.setProperty('--chat-max', cssValue);
    btn.textContent = '↔ ' + label(value);
    btn.title = '聊天区宽度：' + label(value) + '（点击循环：全宽 → 1800 → 1500 → 1200）';
    try { localStorage.setItem('ds-chat-w', String(value)); } catch (e) {}
  };
  btn.onclick = () => apply(idx + 1);
  apply(idx);
})();

let historyLoaded = false;
async function boot() {
  /* v68.5：就绪标记（window.__dsReady）——启动期 loadInfo/loadHistory 会重绘 thread，
     自动化/E2E 应等它完成再交互，避免刚发出去的消息被初始化刷掉。 */
  try {
    await tabIdReady;
    await loadInfo();
    try {
      const st = await (await fetch('/api/tab/status')).json();
      if (st.active) { historyLoaded = true; await resumeActive(); return; }
    } catch (e) {}
    if (!historyLoaded) { historyLoaded = true; await loadHistory(); }
  } finally {
    window.__dsReady = true;
  }
}
boot();
setInterval(loadInfo, 20000);
</script>
</body>
</html>
"""





