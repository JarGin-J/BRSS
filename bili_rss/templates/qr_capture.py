"""Mobile capture page template for B站 cookie QR scan flow."""

TEMPLATE_QR_CAPTURE = r'''<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0, maximum-scale=1.0, user-scalable=no">
<title>BiliRSS · Cookie 登录</title>
<style>
* { margin: 0; padding: 0; box-sizing: border-box; }
body {
  font-family: -apple-system, "Microsoft YaHei", "PingFang SC", sans-serif;
  background: #0f1117;
  color: #c0caf5;
  min-height: 100vh;
  display: flex;
  align-items: center;
  justify-content: center;
  padding: 20px;
}
.card {
  background: #1a1b26;
  border: 1px solid #2e3047;
  border-radius: 16px;
  padding: 28px 24px;
  width: 100%;
  max-width: 400px;
}
.icon { font-size: 48px; text-align: center; margin-bottom: 12px; }
h2 { font-size: 20px; text-align: center; margin-bottom: 6px; color: #c0caf5; }
.subtitle { font-size: 13px; text-align: center; color: #787c99; margin-bottom: 24px; }

/* Steps */
.steps { margin-bottom: 20px; }
.step {
  display: flex;
  align-items: flex-start;
  gap: 10px;
  margin-bottom: 12px;
  padding: 12px;
  background: #24253a;
  border-radius: 10px;
}
.step-num {
  width: 26px; height: 26px;
  background: #7aa2f7;
  color: #fff;
  border-radius: 50%;
  display: flex; align-items: center; justify-content: center;
  font-size: 13px; font-weight: 700;
  flex-shrink: 0;
}
.step-text { font-size: 13px; line-height: 1.5; color: #a9b1d6; }
.step-text a { color: #7aa2f7; }
.step-text code {
  background: #1e1f31;
  padding: 2px 6px;
  border-radius: 4px;
  font-size: 12px;
  color: #bb9af7;
}

/* Cookie input */
textarea {
  width: 100%;
  padding: 12px;
  background: #24253a;
  border: 1px solid #2e3047;
  border-radius: 10px;
  color: #c0caf5;
  font-size: 13px;
  font-family: monospace;
  min-height: 100px;
  resize: vertical;
  margin-bottom: 6px;
  transition: border-color 0.2s;
}
textarea:focus { outline: none; border-color: #7aa2f7; }

.char-count { font-size: 11px; color: #787c99; text-align: right; margin-bottom: 16px; }

/* Buttons */
.btn {
  width: 100%;
  padding: 14px;
  border: none;
  border-radius: 10px;
  font-size: 15px;
  font-weight: 600;
  cursor: pointer;
  font-family: inherit;
  transition: all 0.2s;
}
.btn-primary { background: #7aa2f7; color: #fff; }
.btn-primary:hover { background: #6b91e0; }
.btn-primary:disabled { opacity: 0.5; cursor: not-allowed; }
.btn-ghost {
  background: transparent;
  border: 1px solid #2e3047;
  color: #a9b1d6;
  margin-top: 8px;
}
.btn-ghost:hover { border-color: #7aa2f7; color: #7aa2f7; }

/* Status */
.status { text-align: center; margin-top: 12px; font-size: 13px; }
.status.success { color: #9ece6a; }
.status.error { color: #f7768e; }
.status.info { color: #7dcfff; }

/* IP display */
.ip-info {
  text-align: center;
  font-size: 12px;
  color: #787c99;
  margin-bottom: 16px;
  padding: 6px 12px;
  background: #24253a;
  border-radius: 8px;
  display: inline-block;
  width: 100%;
}

/* Divider */
.divider {
  display: flex; align-items: center;
  gap: 10px; margin: 20px 0;
  color: #787c99; font-size: 12px;
}
.divider::before, .divider::after {
  content: ''; flex: 1;
  height: 1px; background: #2e3047;
}

/* Snippet box */
.snippet-box {
  background: #1e1f31;
  border: 1px solid #2e3047;
  border-radius: 8px;
  padding: 12px;
  margin-bottom: 12px;
  position: relative;
}
.snippet-box pre {
  font-size: 11px;
  color: #a9b1d6;
  white-space: pre-wrap;
  word-break: break-all;
  font-family: 'SF Mono', 'Fira Code', monospace;
  max-height: 120px;
  overflow-y: auto;
}
.copy-snippet {
  position: absolute;
  top: 8px; right: 8px;
  padding: 4px 10px;
  background: #7aa2f7;
  color: #fff;
  border: none;
  border-radius: 4px;
  font-size: 11px;
  cursor: pointer;
  font-family: inherit;
}

/* Footer */
.footer {
  text-align: center;
  font-size: 11px;
  color: #787c99;
  margin-top: 20px;
  padding-top: 16px;
  border-top: 1px solid #2e3047;
}
.footer span { color: #7aa2f7; }
</style>
</head>
<body>
<div class="card">
  <div class="icon">🍪</div>
  <h2>绑定 B站 Cookie</h2>
  <p class="subtitle">扫码后将 B站 Cookie 粘贴到下方</p>

  <div class="ip-info">
    📍 你的 IP：<strong id="clientIp">检测中...</strong>
  </div>

  <div class="steps">
    <div class="step">
      <div class="step-num">1</div>
      <div class="step-text">在手机浏览器打开 <a href="https://m.bilibili.com" target="_blank">m.bilibili.com</a> 并登录</div>
    </div>
    <div class="step">
      <div class="step-num">2</div>
      <div class="step-text">点击下方「📋 复制脚本」按钮，然后粘贴到 B站 页面的地址栏，按回车</div>
    </div>
    <div class="step">
      <div class="step-num">3</div>
      <div class="step-text">或手动获取 Cookie 后粘贴到下方文本框提交</div>
    </div>
  </div>

  <div class="snippet-box" id="snippetBox">
    <button class="copy-snippet" onclick="copySnippet()">📋 复制脚本</button>
    <pre id="snippetCode">javascript:(function(){var c=document.cookie;if(!c){alert('请先登录B站')}else{fetch('{{ submit_url }}',{method:'POST',mode:'cors',headers:{'Content-Type':'application/x-www-form-urlencoded'},body:'token={{ token }}&cookie='+encodeURIComponent(c)+'&nickname='+(document.querySelector('.nickname')||{}).textContent||''}).then(r=>r.json()).then(d=>{if(d.ok){document.body.innerHTML='<div style=text-align:center;padding:60px 20px;font-size:18px>✅ Cookie 已同步！</div>'}else{alert('提交失败:'+(d.error||'请重试'))}})}})()</pre>
  </div>

  <div class="divider">或手动粘贴</div>

  <textarea id="cookieInput" placeholder="粘贴 B站 Cookie 字符串到此处...&#10;&#10;例如：SESSDATA=xxx; bili_jct=xxx; DedeUserID=xxx; ..." oninput="updateCharCount()"></textarea>
  <div class="char-count" id="charCount">0 字符</div>

  <button class="btn btn-primary" id="submitBtn" onclick="submitCookie()" disabled>🔐 提交 Cookie</button>
  <button class="btn btn-ghost" onclick="showHelp()">💡 如何获取 Cookie？</button>

  <div class="status" id="statusMsg"></div>
</div>

<div class="footer">
  <span>BiliRSS</span> · B站音频 RSS 管理 · Cookie 仅用于 B站 API 调用
</div>

<script>
const TOKEN = '{{ token }}';
const SUBMIT_URL = '{{ submit_url }}';

// Detect client IP
async function detectIp() {
  try {
    const resp = await fetch('/qr/ip');
    const data = await resp.json();
    document.getElementById('clientIp').textContent = data.ip || '未知';
  } catch(e) {
    document.getElementById('clientIp').textContent = '检测失败';
  }
}
detectIp();

// Char count
function updateCharCount() {
  const len = document.getElementById('cookieInput').value.length;
  document.getElementById('charCount').textContent = len + ' 字符';
  document.getElementById('submitBtn').disabled = len < 10;
}

// Copy snippet to clipboard
function copySnippet() {
  const code = document.getElementById('snippetCode').textContent
    .replace(/^javascript:/, '');
  navigator.clipboard.writeText(
    'javascript:(function(){var c=document.cookie;if(!c){alert("请先登录B站")}else{fetch("' + SUBMIT_URL + '",{method:"POST",mode:"cors",headers:{"Content-Type":"application/x-www-form-urlencoded"},body:"token=' + TOKEN + '&cookie="+encodeURIComponent(c)+"&nickname="+((document.querySelector(".nickname")||{}).textContent||"")}).then(r=>r.json()).then(d=>{if(d.ok){document.body.innerHTML="<div style=text-align:center;padding:60px 20px;font-size:18px>✅ Cookie 已同步！</div>"}else{alert("提交失败:"+(d.error||"请重试"))}})}})()'
  ).then(() => {
    showStatus('✅ 已复制！请到 B站 页面地址栏粘贴并回车', 'success');
  }).catch(() => {
    showStatus('复制失败，请手动选择代码复制', 'error');
  });
}

// Submit cookie
async function submitCookie() {
  const cookie = document.getElementById('cookieInput').value.trim();
  if (!cookie || cookie.length < 10) {
    showStatus('请输入有效的 Cookie', 'error');
    return;
  }

  const btn = document.getElementById('submitBtn');
  btn.disabled = true;
  btn.textContent = '提交中...';
  showStatus('正在提交...', 'info');

  try {
    const form = new URLSearchParams();
    form.append('token', TOKEN);
    form.append('cookie', cookie);
    form.append('nickname', '');

    const resp = await fetch(SUBMIT_URL, {
      method: 'POST',
      headers: { 'Content-Type': 'application/x-www-form-urlencoded' },
      body: form.toString()
    });
    const data = await resp.json();

    if (data.ok) {
      showStatus('✅ Cookie 已成功绑定！可以关闭此页面', 'success');
      btn.textContent = '✅ 已完成';
      btn.style.background = '#9ece6a';
    } else {
      showStatus('❌ ' + (data.error || '提交失败，请重试或刷新页面'), 'error');
      btn.disabled = false;
      btn.textContent = '🔐 提交 Cookie';
    }
  } catch(e) {
    showStatus('网络错误，请检查连接后重试', 'error');
    btn.disabled = false;
    btn.textContent = '🔐 提交 Cookie';
  }
}

function showStatus(msg, type) {
  const el = document.getElementById('statusMsg');
  el.textContent = msg;
  el.className = 'status ' + (type || 'info');
}

function showHelp() {
  alert(
    '📱 获取 B站 Cookie 的方法：\n\n' +
    '方法一（推荐）：\n' +
    '1. 点击「复制脚本」按钮\n' +
    '2. 在浏览器打开 m.bilibili.com 并登录\n' +
    '3. 在地址栏粘贴脚本，按回车\n' +
    '4. 看到 ✅ 提示表示成功\n\n' +
    '方法二（手动）：\n' +
    '1. 在浏览器打开 m.bilibili.com 并登录\n' +
    '2. 在地址栏输入 javascript:alert(document.cookie)\n' +
    '3. 复制弹出框中的全部内容\n' +
    '4. 粘贴到本页面的文本框中提交\n\n' +
    '⚠️ Cookie 包含登录信息，请勿分享给他人！'
  );
}
</script>
</body>
</html>
'''
