/**
 * Claudia — Apple HIG / Liquid Glass Frontend Controller
 * Connects to Python PyQt5 host over QWebChannel (window.claudiaBridge).
 */
(function () {
  'use strict';

  const ENGINE_DEFAULTS = {
    google: { short: 'Google', baseUrl: 'https://translate.googleapis.com', model: '', isLLM: false },
    deepseek: { short: 'DeepSeek', baseUrl: 'https://api.deepseek.com/v1', model: 'deepseek-chat', isLLM: true },
    openai: { short: 'OpenAI', baseUrl: 'https://api.openai.com/v1', model: 'gpt-4o-mini', isLLM: true },
    gemini: { short: 'Gemini', baseUrl: 'https://generativelanguage.googleapis.com/v1beta/openai', model: 'gemini-2.5-flash', isLLM: true },
    deepl: { short: 'DeepL', baseUrl: '', model: '', isLLM: false },
    custom: { short: 'Custom', baseUrl: 'https://api.openai.com/v1', model: 'gpt-4o-mini', isLLM: true },
  };

  let bridge = null;
  let state = {
    config: {
      enabled: true,
      enterToTranslate: true,
      previewBeforeSend: false,
      autoSplitSideChat: true,
      autoCaptureReplies: true,
      autoClipboardTranslate: true,
      displayMode: 'bilingual',
      preserveCode: true,
      dockToClaude: true,
      alwaysOnTop: true,
      theme: 'light',
      engine: 'google',
      apiKey: '',
      apiBaseUrl: '',
      model: '',
      customPrompt: '',
      proxyUrl: '',
    },
    cards: { main: [], side: [] },
    sideVisible: false,
    activePane: 'main',
    iconPng: '../../icons/owl_book_64.png',
    iconLabel: '看书猫头鹰',
    claudeFound: false,
    statusText: '正在连接官方 Claude...',
  };

  let toastTimer = null;
  let activityTimer = null;

  const $ = (id) => document.getElementById(id);

  // -------------------------------------------------------------------------
  // Safe Inline Markdown Formatter (Zero XSS)
  // -------------------------------------------------------------------------

  function appendFormattedInline(container, text) {
    const str = String(text || '');
    const tokenRe = /(`[^`\n]+`|\*\*[^*\n]+\*\*)/g;
    let last = 0;
    let m;
    while ((m = tokenRe.exec(str)) !== null) {
      if (m.index > last) {
        container.appendChild(document.createTextNode(str.slice(last, m.index)));
      }
      const tok = m[0];
      if (tok.startsWith('`') && tok.endsWith('`')) {
        const code = document.createElement('code');
        code.className = 'inline-code';
        code.textContent = tok.slice(1, -1);
        container.appendChild(code);
      } else if (tok.startsWith('**') && tok.endsWith('**')) {
        const strong = document.createElement('strong');
        strong.textContent = tok.slice(2, -2);
        container.appendChild(strong);
      }
      last = m.index + tok.length;
    }
    if (last < str.length) {
      container.appendChild(document.createTextNode(str.slice(last)));
    }
  }

  function appendParagraphText(container, text) {
    const lines = String(text || '').split('\n');
    lines.forEach((line, idx) => {
      if (idx > 0) container.appendChild(document.createElement('br'));
      appendFormattedInline(container, line);
    });
  }

  // -------------------------------------------------------------------------
  // Toast & Activity Status
  // -------------------------------------------------------------------------

  function showToast(msg, ms = 2200) {
    const el = $('toast');
    el.textContent = msg;
    el.classList.add('show');
    if (toastTimer) clearTimeout(toastTimer);
    toastTimer = setTimeout(() => el.classList.remove('show'), ms);
  }

  function setActivity(msg, clearAfterSec = 0) {
    const el = $('activityText');
    el.textContent = msg || '';
    if (activityTimer) clearTimeout(activityTimer);
    if (msg && clearAfterSec > 0) {
      activityTimer = setTimeout(() => {
        if (el.textContent === msg) el.textContent = '';
      }, clearAfterSec * 1000);
    }
  }

  // -------------------------------------------------------------------------
  // Render Toolbar & Layout State
  // -------------------------------------------------------------------------

  function applyConfigUI() {
    const cfg = state.config;
    document.documentElement.setAttribute('data-theme', cfg.theme || 'light');
    document.documentElement.setAttribute('data-mode', cfg.displayMode || 'bilingual');

    $('enableBtn').classList.toggle('active', !!cfg.enabled);
    $('enableLabel').textContent = cfg.enabled ? '已开启' : '已暂停';

    $('modeBilingualBtn').classList.toggle('active', cfg.displayMode !== 'zh-only');
    $('modeZhBtn').classList.toggle('active', cfg.displayMode === 'zh-only');

    $('dockBtn').classList.toggle('active', !!cfg.dockToClaude);
    $('topBtn').classList.toggle('active', !!cfg.alwaysOnTop);

    const engMeta = ENGINE_DEFAULTS[cfg.engine] || ENGINE_DEFAULTS.google;
    $('engineBadge').textContent = engMeta.short;

    // Theme icon (Sun in dark mode, Moon in light mode)
    $('themeIcon').innerHTML =
      cfg.theme === 'dark'
        ? '<circle cx="12" cy="12" r="4"/><path d="M12 2v2M12 20v2M4.93 4.93l1.41 1.41M17.66 17.66l1.41 1.41M2 12h2M20 12h2M4.93 19.07l1.41-1.41M17.66 6.34l1.41-1.41"/>'
        : '<path d="M21 12.79A9 9 0 1 1 11.21 3 7 7 0 0 0 21 12.79z"/>';

    updateSideVisibilityUI();
  }

  function updateSideVisibilityUI() {
    const vis = !!state.sideVisible;
    $('paneSide').classList.toggle('hidden', !vis);
    $('paneSplitter').classList.toggle('hidden', !vis);
    $('sideToggleBtn').classList.toggle('active-side', vis);
    $('sideToggleLabel').textContent = vis ? '双栏' : '侧栏';

    if (!vis) {
      $('paneMain').style.flex = '1 1 0';
      $('paneSide').style.flex = '1 1 0';
    }

    $('paneMain').classList.toggle('active-pane', state.activePane !== 'side');
    $('paneSide').classList.toggle('active-pane', state.activePane === 'side');
  }

  function updateIconUI() {
    if (state.iconPng) {
      $('owlAvatarImg').src = state.iconPng;
      document.querySelectorAll('.empty-owl').forEach((img) => {
        img.src = state.iconPng;
      });
    }
  }

  // -------------------------------------------------------------------------
  // Render Pane Feeds
  // -------------------------------------------------------------------------

  function renderPane(paneId) {
    const feed = paneId === 'side' ? $('feedSide') : $('feedMain');
    const cards = state.cards[paneId] || [];
    feed.innerHTML = '';

    if (cards.length === 0) {
      const empty = document.createElement('div');
      empty.className = 'empty-state';

      const img = document.createElement('img');
      img.className = 'empty-owl';
      img.src = state.iconPng;
      img.alt = 'Claudia';
      empty.appendChild(img);

      const title = document.createElement('div');
      title.className = 'empty-title';
      title.textContent = paneId === 'side' ? '侧边栏翻译已就绪' : 'Claudia 已就绪';
      empty.appendChild(title);

      const tips = document.createElement('div');
      tips.className = 'empty-tips';
      if (paneId === 'side') {
        tips.innerHTML =
          '<div>在官方侧边栏输入中文按 <span class="kbd">Enter</span>，保留引用并译英发送</div>' +
          '<div>侧边栏英文回复将自动呈现在这里，与主栏完全隔离</div>';
      } else {
        tips.innerHTML =
          '<div>在官方 Claude 主栏或划词注释框打中文按 <span class="kbd">Enter</span> 自动译英</div>' +
          '<div>回复完成后自动双语对照，点官方「复制」保留完整代码块</div>' +
          '<div>打开官方侧边栏时，Claudia 将自动同步展开双栏</div>';
      }
      empty.appendChild(tips);
      feed.appendChild(empty);
      return;
    }

    cards.forEach((card, cardIdx) => {
      const el = document.createElement('article');
      if (card.kind === 'error') {
        el.className = 'card card-error';
        el.textContent = `提示：${card.message}`;
        feed.appendChild(el);
        return;
      }

      if (card.kind === 'sent' || card.kind === 'comment') {
        el.className = card.kind === 'comment' ? 'card card-comment' : 'card card-sent';

        const hdr = document.createElement('div');
        hdr.className = 'card-header';
        const meta = document.createElement('div');
        meta.className = 'card-meta';
        const badge = document.createElement('span');
        badge.className = 'card-badge';
        badge.textContent = card.kind === 'comment' ? '划词注释' : '已发送';
        meta.appendChild(badge);
        meta.appendChild(document.createTextNode(card.meta || ''));
        hdr.appendChild(meta);
        el.appendChild(hdr);

        const zh = document.createElement('div');
        zh.className = 'sent-zh';
        zh.textContent = card.zh || '';
        el.appendChild(zh);

        const en = document.createElement('div');
        en.className = 'sent-en';
        en.textContent = card.en || '';
        el.appendChild(en);
        feed.appendChild(el);
        return;
      }

      // Claude Reply Card
      el.className = 'card';
      const hdr = document.createElement('div');
      hdr.className = 'card-header';

      const meta = document.createElement('div');
      meta.className = 'card-meta';
      const badge = document.createElement('span');
      badge.className = 'card-badge';
      badge.textContent = 'Claude';
      meta.appendChild(badge);
      meta.appendChild(document.createTextNode(card.meta || ''));

      const actions = document.createElement('div');
      actions.className = 'card-actions';

      const copyBtn = document.createElement('button');
      copyBtn.className = 'ghost-btn';
      copyBtn.textContent = '复制中文';
      copyBtn.addEventListener('click', () => {
        const md = buildChineseMarkdown(card);
        if (bridge) bridge.copyText(md, '已复制中文译文');
        copyBtn.textContent = '已复制 ✓';
        setTimeout(() => (copyBtn.textContent = '复制中文'), 1500);
      });

      const reBtn = document.createElement('button');
      reBtn.className = 'ghost-btn';
      reBtn.textContent = '重译';
      reBtn.addEventListener('click', () => {
        if (bridge) bridge.retranslateCard(paneId, cardIdx);
      });

      actions.appendChild(copyBtn);
      actions.appendChild(reBtn);
      hdr.appendChild(meta);
      hdr.appendChild(actions);
      el.appendChild(hdr);

      const segWrap = document.createElement('div');
      segWrap.className = 'reply-segments';

      (card.segments || []).forEach((seg) => {
        if (seg.type === 'code') {
          const codeCard = document.createElement('div');
          codeCard.className = 'code-card';

          const ch = document.createElement('div');
          ch.className = 'code-header';
          const left = document.createElement('div');
          left.className = 'code-dots';
          left.innerHTML = '<span class="code-dot r"></span><span class="code-dot y"></span><span class="code-dot g"></span>';
          const langSpan = document.createElement('span');
          langSpan.style.marginLeft = '6px';
          langSpan.textContent = seg.lang || 'code';
          left.appendChild(langSpan);

          const cp = document.createElement('button');
          cp.className = 'code-copy-btn';
          cp.textContent = '复制代码';
          cp.addEventListener('click', () => {
            if (bridge) bridge.copyText(seg.text || '', '代码已复制');
            cp.textContent = '已复制 ✓';
            setTimeout(() => (cp.textContent = '复制代码'), 1400);
          });

          ch.appendChild(left);
          ch.appendChild(cp);
          codeCard.appendChild(ch);

          const pre = document.createElement('pre');
          pre.className = 'code-pre';
          pre.textContent = seg.text || '';
          codeCard.appendChild(pre);
          segWrap.appendChild(codeCard);
        } else {
          const pair = document.createElement('div');
          pair.className = 'seg-pair';
          const enTxt = seg.en || '';
          const zhTxt = seg.zh || '';

          if (enTxt && zhTxt && enTxt !== zhTxt) {
            const enDiv = document.createElement('div');
            enDiv.className = 'seg-en';
            appendParagraphText(enDiv, enTxt);
            pair.appendChild(enDiv);
          }

          const zhDiv = document.createElement('div');
          zhDiv.className = 'seg-zh';
          appendParagraphText(zhDiv, zhTxt || enTxt);
          pair.appendChild(zhDiv);
          segWrap.appendChild(pair);
        }
      });

      el.appendChild(segWrap);
      feed.appendChild(el);
    });

    feed.scrollTop = feed.scrollHeight;
  }

  function buildChineseMarkdown(card) {
    return (card.segments || [])
      .map((s) => (s.type === 'code' ? `\`\`\`${s.lang || ''}\n${s.text || ''}\n\`\`\`` : s.zh || s.en || ''))
      .filter(Boolean)
      .join('\n\n');
  }

  // -------------------------------------------------------------------------
  // Settings Sheet Logic
  // -------------------------------------------------------------------------

  function syncSettingsFieldsVisibility(prefillDefaults = false) {
    const eng = $('cfgEngine').value;
    const meta = ENGINE_DEFAULTS[eng] || ENGINE_DEFAULTS.google;
    const isGoogle = eng === 'google';
    $('fieldApiKey').style.display = isGoogle ? 'none' : 'flex';
    $('fieldBaseUrl').style.display = isGoogle ? 'none' : 'flex';
    $('fieldModel').style.display = meta.isLLM ? 'flex' : 'none';
    $('fieldPrompt').style.display = meta.isLLM ? 'flex' : 'none';

    if (prefillDefaults) {
      $('cfgBaseUrl').value = meta.baseUrl;
      $('cfgModel').value = meta.model;
    }
  }

  function openSettings() {
    const c = state.config;
    $('cfgEnabled').checked = !!c.enabled;
    $('cfgEnterSend').checked = !!c.enterToTranslate;
    $('cfgPreview').checked = !!c.previewBeforeSend;
    $('cfgAutoSplit').checked = !!c.autoSplitSideChat;
    $('cfgAutoReply').checked = !!c.autoCaptureReplies;
    $('cfgAutoClip').checked = !!c.autoClipboardTranslate;
    $('cfgPreserveCode').checked = !!c.preserveCode;
    $('cfgDock').checked = !!c.dockToClaude;
    $('cfgTop').checked = !!c.alwaysOnTop;
    $('cfgEngine').value = c.engine || 'google';
    $('cfgApiKey').value = c.apiKey || '';
    $('cfgBaseUrl').value = c.apiBaseUrl || '';
    $('cfgModel').value = c.model || '';
    $('cfgPrompt').value = c.customPrompt || '';
    $('cfgProxy').value = c.proxyUrl || '';
    $('testBanner').className = 'test-banner';
    $('testBanner').textContent = '';

    syncSettingsFieldsVisibility(false);
    $('settingsBackdrop').classList.add('open');
  }

  function closeSettings() {
    $('settingsBackdrop').classList.remove('open');
  }

  function collectSettingsDraft() {
    return {
      ...state.config,
      enabled: $('cfgEnabled').checked,
      enterToTranslate: $('cfgEnterSend').checked,
      previewBeforeSend: $('cfgPreview').checked,
      autoSplitSideChat: $('cfgAutoSplit').checked,
      autoCaptureReplies: $('cfgAutoReply').checked,
      autoClipboardTranslate: $('cfgAutoClip').checked,
      preserveCode: $('cfgPreserveCode').checked,
      dockToClaude: $('cfgDock').checked,
      alwaysOnTop: $('cfgTop').checked,
      engine: $('cfgEngine').value,
      apiKey: $('cfgApiKey').value.trim(),
      apiBaseUrl: $('cfgBaseUrl').value.trim(),
      model: $('cfgModel').value.trim(),
      customPrompt: $('cfgPrompt').value.trim(),
      proxyUrl: $('cfgProxy').value.trim(),
    };
  }

  // -------------------------------------------------------------------------
  // Draggable Dual-Pane Splitter & Auto-Grow Textarea
  // -------------------------------------------------------------------------

  function setupSplitter() {
    const splitter = $('paneSplitter');
    const ws = $('workspace');
    const pMain = $('paneMain');
    const pSide = $('paneSide');
    let dragging = false;

    splitter.addEventListener('mousedown', (e) => {
      dragging = true;
      splitter.classList.add('dragging');
      e.preventDefault();
    });

    window.addEventListener('mousemove', (e) => {
      if (!dragging) return;
      const rect = ws.getBoundingClientRect();
      const ratio = Math.max(0.28, Math.min(0.72, (e.clientX - rect.left) / rect.width));
      pMain.style.flex = `${ratio} 1 0`;
      pSide.style.flex = `${1 - ratio} 1 0`;
    });

    window.addEventListener('mouseup', () => {
      if (!dragging) return;
      dragging = false;
      splitter.classList.remove('dragging');
    });
  }

  function setupComposer(inputId, paneId) {
    const ta = $(inputId);
    const autoSize = () => {
      ta.style.height = 'auto';
      ta.style.height = Math.min(88, Math.max(24, ta.scrollHeight)) + 'px';
    };
    ta.addEventListener('input', autoSize);
    ta.addEventListener('keydown', (e) => {
      if (e.isComposing || e.keyCode === 229) return;
      if (e.key === 'Enter' && !e.shiftKey) {
        e.preventDefault();
        const txt = ta.value.trim();
        if (!txt) return;
        ta.value = '';
        autoSize();
        if (bridge) bridge.sendFromPane(paneId, txt);
      }
    });
  }

  // -------------------------------------------------------------------------
  // Wire UI Events
  // -------------------------------------------------------------------------

  function bindEvents() {
    $('owlAvatarBtn').addEventListener('click', () => bridge && bridge.cycleIcon());
    $('launchClaudeBtn').addEventListener('click', () => bridge && bridge.launchClaude());
    $('themeBtn').addEventListener('click', () => {
      const next = state.config.theme === 'dark' ? 'light' : 'dark';
      bridge && bridge.updateConfig(JSON.stringify({ theme: next }));
    });
    $('enableBtn').addEventListener('click', () => {
      bridge && bridge.updateConfig(JSON.stringify({ enabled: !state.config.enabled }));
    });
    $('modeBilingualBtn').addEventListener('click', () => {
      bridge && bridge.updateConfig(JSON.stringify({ displayMode: 'bilingual' }));
    });
    $('modeZhBtn').addEventListener('click', () => {
      bridge && bridge.updateConfig(JSON.stringify({ displayMode: 'zh-only' }));
    });
    $('sideToggleBtn').addEventListener('click', () => bridge && bridge.toggleSidePane());
    $('dockBtn').addEventListener('click', () => {
      bridge && bridge.updateConfig(JSON.stringify({ dockToClaude: !state.config.dockToClaude }));
    });
    $('topBtn').addEventListener('click', () => {
      bridge && bridge.updateConfig(JSON.stringify({ alwaysOnTop: !state.config.alwaysOnTop }));
    });
    $('clipBtn').addEventListener('click', () => bridge && bridge.translateClipboard());

    $('settingsBtn').addEventListener('click', openSettings);
    $('closeSettingsBtn').addEventListener('click', closeSettings);
    $('cancelSettingsBtn').addEventListener('click', closeSettings);
    $('settingsBackdrop').addEventListener('click', (e) => {
      if (e.target === $('settingsBackdrop')) closeSettings();
    });
    $('cfgEngine').addEventListener('change', () => syncSettingsFieldsVisibility(true));
    $('toggleKeyBtn').addEventListener('click', () => {
      const inp = $('cfgApiKey');
      const isPwd = inp.type === 'password';
      inp.type = isPwd ? 'text' : 'password';
      $('toggleKeyBtn').textContent = isPwd ? '隐藏' : '显示';
    });
    $('testEngineBtn').addEventListener('click', () => {
      const banner = $('testBanner');
      banner.className = 'test-banner visible';
      banner.textContent = '正在发送测试翻译请求...';
      $('testEngineBtn').disabled = true;
      if (bridge) bridge.testEngine(JSON.stringify(collectSettingsDraft()));
    });
    $('saveSettingsBtn').addEventListener('click', () => {
      const draft = collectSettingsDraft();
      if (bridge) bridge.updateConfig(JSON.stringify(draft));
      closeSettings();
      showToast('设置已保存');
    });

    document.querySelectorAll('[data-scan]').forEach((btn) => {
      btn.addEventListener('click', () => bridge && bridge.manualScan(btn.getAttribute('data-scan')));
    });
    document.querySelectorAll('[data-clear]').forEach((btn) => {
      btn.addEventListener('click', () => {
        const pane = btn.getAttribute('data-clear');
        state.cards[pane] = [];
        renderPane(pane);
        if (bridge) bridge.clearPane(pane);
      });
    });
    document.querySelectorAll('[data-send]').forEach((btn) => {
      btn.addEventListener('click', () => {
        const pane = btn.getAttribute('data-send');
        const ta = pane === 'side' ? $('inputSide') : $('inputMain');
        const txt = ta.value.trim();
        if (!txt) return;
        ta.value = '';
        ta.style.height = 'auto';
        if (bridge) bridge.sendFromPane(pane, txt);
      });
    });

    setupSplitter();
    setupComposer('inputMain', 'main');
    setupComposer('inputSide', 'side');
  }

  // -------------------------------------------------------------------------
  // Host -> Frontend Event Handler (called via PyQt5 signal)
  // -------------------------------------------------------------------------

  function handleHostEvent(rawJson) {
    let evt;
    try {
      evt = JSON.parse(rawJson);
    } catch {
      return;
    }
    const { type, data } = evt;

    if (type === 'init') {
      state.config = { ...state.config, ...(data.config || {}) };
      state.sideVisible = !!data.sideVisible;
      state.activePane = data.activePane || 'main';
      if (data.iconPng) state.iconPng = data.iconPng;
      if (data.iconLabel) state.iconLabel = data.iconLabel;
      state.cards = data.cards || { main: [], side: [] };
      applyConfigUI();
      updateIconUI();
      renderPane('main');
      renderPane('side');
      return;
    }

    if (type === 'config') {
      state.config = { ...state.config, ...(data || {}) };
      applyConfigUI();
      return;
    }

    if (type === 'status') {
      state.claudeFound = !!data.found;
      state.activePane = data.activePane || 'main';
      $('statusDot').classList.toggle('connected', state.claudeFound);
      $('statusText').textContent = data.text || (state.claudeFound ? '已连接官方 Claude' : '未检测到官方 Claude');
      $('launchClaudeBtn').style.display = state.claudeFound ? 'none' : 'inline-flex';
      if (typeof data.sideVisible === 'boolean' && data.sideVisible !== state.sideVisible) {
        state.sideVisible = data.sideVisible;
      }
      updateSideVisibilityUI();
      return;
    }

    if (type === 'sideVisible') {
      state.sideVisible = !!data.visible;
      updateSideVisibilityUI();
      return;
    }

    if (type === 'cards') {
      const pane = data.pane || 'main';
      state.cards[pane] = data.cards || [];
      if (pane === 'side' && !state.sideVisible) {
        state.sideVisible = true;
        updateSideVisibilityUI();
      }
      renderPane(pane);
      return;
    }

    if (type === 'icon') {
      state.iconPng = data.pngUrl || state.iconPng;
      state.iconLabel = data.label || state.iconLabel;
      updateIconUI();
      if (data.toast) showToast(data.toast, 2400);
      return;
    }

    if (type === 'activity') {
      setActivity(data.text || '', data.clearAfter || 0);
      return;
    }

    if (type === 'toast') {
      showToast(data.text || '', data.ms || 2000);
      return;
    }

    if (type === 'testResult') {
      $('testEngineBtn').disabled = false;
      const banner = $('testBanner');
      banner.className = `test-banner visible ${data.ok ? 'ok' : 'err'}`;
      banner.textContent = data.message || '';
    }
  }

  // Expose for automated verification
  window.__CLAUDIA_DEBUG_STATE__ = () => state;

  function boot() {
    bindEvents();
    applyConfigUI();
    renderPane('main');
    renderPane('side');

    if (typeof QWebChannel !== 'undefined' && window.qt && window.qt.webChannelTransport) {
      new QWebChannel(window.qt.webChannelTransport, (channel) => {
        bridge = channel.objects.claudiaBridge;
        bridge.hostEvent.connect(handleHostEvent);
        bridge.frontendReady();
      });
    }
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', boot, { once: true });
  } else {
    boot();
  }
})();
