/* PyMo integrated AI chat.  API keys live only in localStorage on this device. */
(function () {
  'use strict';

  const FALLBACK_PROVIDERS = [
    {id:'openrouter', name:'OpenRouter', default_model:'openai/gpt-4o-mini', key_url:'https://openrouter.ai/settings/keys', docs_url:'https://openrouter.ai/docs/guides/features/compatibility'},
    {id:'gemini', name:'Gemini', default_model:'gemini-helium', key_url:'https://aistudio.google.com/apikey', docs_url:'https://ai.google.dev/gemini-api/docs/generate-content/get-started'},
    {id:'openai', name:'OpenAI', default_model:'gpt-4o-mini', key_url:'https://platform.openai.com/api-keys', docs_url:'https://platform.openai.com/docs/api-reference/chat/create'},
    {id:'groq', name:'Groq', default_model:'openai/gpt-oss-120b', key_url:'https://console.groq.com/keys', docs_url:'https://console.groq.com/docs/quickstart'},
    {id:'grok', name:'Grok (xAI)', default_model:'grok-4.7', key_url:'https://console.x.ai/team/default/api-keys', docs_url:'https://docs.x.ai/developers/quickstart'}
  ];
  const SETTINGS_KEY = 'pyra_ai_settings_v1';
  const CHATS_KEY = 'pyra_ai_chats_v1';
  const TOOL_LABELS = {
    find_file:'البحث عن ملف', search_files:'البحث في الملفات', list_files:'قائمة الملفات',
    read_file:'قراءة ملف', write_file:'كتابة ملف', delete_file:'حذف ملف', lint_file:'فحص الكود',
    run_file:'تشغيل ملف', install_package:'تثبيت/ترقية حزم', uninstall_package:'إلغاء تثبيت حزمة'
  };
  const STAR_SVG = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="m12 3 2.7 5.5 6.1.9-4.4 4.3 1 6.1-5.4-2.9-5.4 2.9 1-6.1-4.4-4.3 6.1-.9L12 3Z"/><path d="m12 7 .8 1.7 1.9.3-1.4 1.3.3 1.9-1.6-.9-1.6.9.3-1.9-1.4-1.3 1.9-.3L12 7Z"/></svg>';
  const BackSVG = '<svg class="ic" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M19 12H5"/><path d="m12 19-7-7 7-7"/></svg>';
  const HistorySVG = '<svg class="ic" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M3 12a9 9 0 1 0 3-6.7L3 8"/><path d="M3 3v5h5"/><path d="M12 7v5l3 2"/></svg>';
  const PlusSVG = '<svg class="ic" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"><path d="M12 5v14M5 12h14"/></svg>';
  const SettingsSVG = '<svg class="ic" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="12" r="3"/><path d="M19.4 15a1.65 1.65 0 0 0 .33 1.82l.06.06a2 2 0 1 1-2.83 2.83l-.06-.06a1.65 1.65 0 0 0-1.82-.33 1.65 1.65 0 0 0-1 1.51V21h-4v-.09a1.65 1.65 0 0 0-1-1.51 1.65 1.65 0 0 0-1.82.33l-.06.06a2 2 0 1 1-2.83-2.83l.06-.06a1.65 1.65 0 0 0 .33-1.82 1.65 1.65 0 0 0-1.51-1H3v-4h.09a1.65 1.65 0 0 0 1.51-1 1.65 1.65 0 0 0-.33-1.82l-.06-.06a2 2 0 1 1 2.83-2.83l.06.06a1.65 1.65 0 0 0 1.82.33h.01a1.65 1.65 0 0 0 1-1.51V3h4v.09a1.65 1.65 0 0 0 1 1.51h.01a1.65 1.65 0 0 0 1.82-.33l.06-.06a2 2 0 1 1 2.83 2.83l-.06.06a1.65 1.65 0 0 0-.33 1.82v.01a1.65 1.65 0 0 0 1.51 1H21v4h-.09a1.65 1.65 0 0 0-1.51 1Z"/></svg>';
  const SendSVG = '<svg class="ic" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="m22 2-7 20-4-9-9-4 20-7Z"/><path d="M22 2 11 13"/></svg>';

  const state = {
    providers: FALLBACK_PROVIDERS.slice(), settings: null, chats: [], current: null,
    busy: false, run: 0, pendingApproval: null, els: {}, initialized: false,
    providersLoaded: false, catalog: null, catalogBusy: false, catalogRun: 0
  };

  function qs(selector, root) { return (root || document).querySelector(selector); }
  function qsa(selector, root) { return Array.from((root || document).querySelectorAll(selector)); }
  function esc(value) {
    return String(value == null ? '' : value).replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
  }
  function safeUrl(value) {
    try { const u = new URL(String(value)); return u.protocol === 'https:' ? u.href : '#'; } catch (_) { return '#'; }
  }
  function toast(kind, title, message) {
    if (typeof window.toast === 'function') window.toast(kind, title, message || '', 3600);
    else if (window.console) console[kind === 'err' ? 'error' : 'log'](title + ' ' + (message || ''));
  }
  function uid() {
    try { if (window.crypto && crypto.randomUUID) return crypto.randomUUID(); } catch (_) {}
    return 'chat-' + Date.now().toString(36) + '-' + Math.random().toString(36).slice(2, 9);
  }
  function providerById(id) { return state.providers.find(p => p.id === id) || FALLBACK_PROVIDERS[0]; }
  function defaultSettings() {
    const p = FALLBACK_PROVIDERS[0];
    return {provider:p.id, model:p.default_model, apiKeys:{}, keyTypes:{}};
  }
  function loadSettings() {
    try {
      const raw = JSON.parse(localStorage.getItem(SETTINGS_KEY) || 'null');
      if (raw && typeof raw === 'object') {
        const base = defaultSettings();
        const provider = FALLBACK_PROVIDERS.some(p => p.id === raw.provider) ? raw.provider : base.provider;
        const keyTypes = {};
        if (raw.keyTypes && typeof raw.keyTypes === 'object') {
          Object.keys(raw.keyTypes).forEach(id => {
            if (['auto','free','paid'].includes(String(raw.keyTypes[id]))) keyTypes[id] = String(raw.keyTypes[id]);
          });
        }
        return {provider, model:String(raw.model || providerById(provider).default_model || ''),
          apiKeys:raw.apiKeys && typeof raw.apiKeys === 'object' ? raw.apiKeys : {}, keyTypes};
      }
    } catch (_) {}
    return defaultSettings();
  }
  function persistSettings() {
    try { localStorage.setItem(SETTINGS_KEY, JSON.stringify(state.settings)); return true; }
    catch (_) { toast('err', 'تعذّر الحفظ المحلي', 'قد يكون التخزين ممتلئًا أو معطّلًا'); return false; }
  }
  function loadChats() {
    try {
      const raw = JSON.parse(localStorage.getItem(CHATS_KEY) || '[]');
      if (Array.isArray(raw)) return raw.filter(c => c && c.id && Array.isArray(c.messages)).slice(0, 40);
    } catch (_) {}
    return [];
  }
  function persistChats() {
    try {
      state.chats = state.chats.slice(0, 40).map(c => Object.assign({}, c, {messages:(c.messages || []).slice(-120)}));
      localStorage.setItem(CHATS_KEY, JSON.stringify(state.chats));
    } catch (_) { /* A full storage quota must not stop the editor. */ }
  }
  function currentWorkspace() {
    try { return typeof WS !== 'undefined' ? WS : 'my_workspace'; } catch (_) { return 'my_workspace'; }
  }
  function newChat() {
    cancelAgent();
    const now = Date.now();
    const chat = {id:uid(), title:'محادثة جديدة', messages:[], createdAt:now, updatedAt:now};
    state.chats.unshift(chat); state.current = chat; persistChats(); renderAll();
    if (state.els.input) state.els.input.focus();
    return chat;
  }
  function ensureChat() {
    if (!state.current || !state.chats.some(c => c.id === state.current.id)) {
      if (state.chats.length) state.current = state.chats[0];
      else return newChat();
    }
    return state.current;
  }
  function openChat(chatId) {
    if (chatId) {
      const chat = state.chats.find(c => c.id === chatId);
      if (chat) { cancelAgent(); state.current = chat; }
    }
    ensureChat();
    if (typeof closeSettings === 'function') closeSettings();
    state.els.chat.hidden = false;
    document.body.classList.add('ai-open');
    renderAll(); loadProviders();
    setTimeout(() => { try { state.els.input.focus(); } catch (_) {} }, 60);
  }
  function closeChat() {
    cancelAgent();
    state.els.chat.hidden = true;
    state.els.history.classList.remove('open');
    state.els.historyBackdrop.hidden = true;
    state.els.config.hidden = true;
    document.body.classList.remove('ai-open');
  }
  function toggleHistory(force) {
    const open = typeof force === 'boolean' ? force : !state.els.history.classList.contains('open');
    state.els.history.classList.toggle('open', open);
    state.els.historyBackdrop.hidden = !open;
    if (open) renderHistory();
  }
  function openConfig(force) {
    const show = typeof force === 'boolean' ? force : state.els.config.hidden;
    state.els.config.hidden = !show;
    if (show) { renderConfig(); toggleHistory(false); }
  }

  function providerOptionsMarkup() {
    return state.providers.map(p => '<option value="' + esc(p.id) + '">' + esc(p.name) + '</option>').join('');
  }
  function providerLinksMarkup() {
    return state.providers.map(p => '<a href="' + esc(safeUrl(p.key_url)) + '" target="_blank" rel="noopener noreferrer">' + esc(p.name) + ' · مفتاح API</a>').join('');
  }
  function configMarkup() {
    const options = providerOptionsMarkup();
    const links = providerLinksMarkup();
    return '<div class="ai-config-grid">' +
      '<label>المزود<select data-ai-field="provider">' + options + '</select></label>' +
      '<label>نوع المفتاح<select data-ai-field="keyType"><option value="auto">تلقائي (حسب بيانات المزود)</option><option value="free">مجاني</option><option value="paid">مدفوع</option></select></label>' +
      '<label class="ai-full">معرّف النموذج<input data-ai-field="model" dir="ltr" spellcheck="false" placeholder="مثال: openai/gpt-4o-mini"></label>' +
      '<label class="ai-full">مفتاح API لهذا المزود<div class="ai-key-wrap"><input data-ai-field="apiKey" type="password" dir="ltr" autocomplete="off" spellcheck="false" placeholder="يُحفظ على هذا الجهاز فقط"><button type="button" class="ai-key-toggle" data-ai-toggle-key title="إظهار/إخفاء المفتاح">👁</button></div></label>' +
      '<div class="ai-config-actions"><button type="button" class="btn btn-run" data-ai-fetch-models>جلب المودلات</button><button type="button" class="btn btn-run" data-ai-save>حفظ محلي</button><button type="button" class="btn" data-ai-clear>مسح مفتاح المزود</button></div>' +
      '<div class="ai-model-results" data-ai-model-results aria-live="polite" hidden></div>' +
      '<p class="ai-privacy">المفتاح يبقى في التخزين المحلي للمتصفح/التطبيق. يُرسل مؤقتًا مع طلب المزود فقط ولا يُحفظ في المحادثات أو سجل الخادم. نوع المفتاح يُستخدم للتصنيف عند غياب بيانات التسعير.</p>' +
      '<div class="ai-provider-links">' + links + '</div></div>';
  }
  function syncConfigFields() {
    const s = state.settings;
    qsa('[data-ai-config]', document).forEach(container => {
      const provider = container.querySelector('[data-ai-field="provider"]');
      const model = container.querySelector('[data-ai-field="model"]');
      const key = container.querySelector('[data-ai-field="apiKey"]');
      const keyType = container.querySelector('[data-ai-field="keyType"]');
      if (provider) provider.value = s.provider;
      if (model) model.value = s.model || '';
      if (key) key.value = (s.apiKeys && s.apiKeys[s.provider]) || '';
      if (keyType) keyType.value = (s.keyTypes && s.keyTypes[s.provider]) || 'auto';
    });
    const p = providerById(s.provider);
    if (state.els.providerLabel) state.els.providerLabel.textContent = p.name + ' · ' + (s.model || 'نموذج غير محدد');
  }
  function renderConfig() {
    qsa('[data-ai-config]').forEach(container => { container.innerHTML = configMarkup(); });
    syncConfigFields();
    renderModelResults();
  }
  function invalidateCatalog() {
    state.catalogRun += 1;
    state.catalogBusy = false;
    state.catalog = null;
    qsa('[data-ai-fetch-models]').forEach(button => { button.disabled = false; });
    renderModelResults();
  }
  function renderModelResults() {
    qsa('[data-ai-model-results]', document).forEach(container => {
      container.innerHTML = '';
      const catalog = state.catalog;
      if (!state.settings || !catalog || catalog.provider !== state.settings.provider) {
        container.hidden = true;
        return;
      }
      container.hidden = false;
      const provider = providerById(catalog.provider);
      const head = document.createElement('div'); head.className = 'ai-model-results-head';
      const title = document.createElement('strong'); title.textContent = 'المودلات المتاحة · ' + (catalog.providerName || provider.name);
      head.appendChild(title); container.appendChild(head);
      const note = document.createElement('p'); note.className = 'ai-model-note';
      const typeLabels = {auto:'تلقائي', free:'مجاني', paid:'مدفوع'};
      note.textContent = 'المصدر: واجهة ' + (catalog.providerName || provider.name) + ' على الإنترنت · نوع المفتاح: ' + (typeLabels[catalog.keyType] || 'تلقائي');
      container.appendChild(note);
      if (catalog.loading || state.catalogBusy) {
        const loading = document.createElement('div'); loading.className = 'ai-model-loading';
        loading.innerHTML = '<span class="ai-spinner"></span><span>جارٍ جلب المودلات من المزود…</span>';
        container.appendChild(loading); return;
      }
      if (catalog.error) {
        const error = document.createElement('div'); error.className = 'ai-model-error'; error.textContent = catalog.error;
        container.appendChild(error); return;
      }
      const models = Array.isArray(catalog.models) ? catalog.models : [];
      if (models.some(model => model.classificationSource === 'key_type')) {
        const keyNote = document.createElement('p'); keyNote.className = 'ai-model-note';
        keyNote.textContent = 'الموديلات التي لم يحدد المزود سعرها صُنفت وفق نوع المفتاح الذي اخترته.';
        container.appendChild(keyNote);
      }
      (catalog.warnings || []).forEach(warning => {
        const item = document.createElement('p'); item.className = 'ai-model-warning'; item.textContent = warning;
        container.appendChild(item);
      });
      [
        {key:'free', title:'مجانية'},
        {key:'paid', title:'مدفوعة'},
        {key:'unknown', title:'غير مصنفة'}
      ].forEach(group => {
        const items = models.filter(model => model.category === group.key);
        if (group.key === 'unknown' && !items.length) return;
        const section = document.createElement('section'); section.className = 'ai-model-group ' + group.key;
        const heading = document.createElement('h4'); heading.textContent = group.title + ' (' + items.length + ')';
        section.appendChild(heading);
        if (!items.length) {
          const empty = document.createElement('p'); empty.className = 'ai-model-empty'; empty.textContent = 'لا توجد موديلات في هذه المجموعة.';
          section.appendChild(empty);
        } else {
          const list = document.createElement('div'); list.className = 'ai-model-list';
          items.forEach(model => {
            const button = document.createElement('button'); button.type = 'button'; button.className = 'ai-model-item';
            button.setAttribute('data-ai-model-id', model.id);
            button.disabled = model.supportsChat === false;
            button.title = model.supportsChat === false ? 'هذا النموذج غير مدعوم بواجهة المحادثة' : 'اختيار ' + model.id;
            const id = document.createElement('span'); id.className = 'ai-model-id'; id.dir = 'ltr'; id.textContent = model.id;
            button.appendChild(id);
            if (model.name && model.name !== model.id) {
              const name = document.createElement('span'); name.className = 'ai-model-name'; name.textContent = model.name;
              button.appendChild(name);
            }
            if (model.supportsChat === false) {
              const unsupported = document.createElement('small'); unsupported.textContent = 'غير مدعوم للمحادثة';
              button.appendChild(unsupported);
            }
            list.appendChild(button);
          });
          section.appendChild(list);
        }
        container.appendChild(section);
      });
    });
  }
  async function fetchModels() {
    if (state.catalogBusy || !state.settings) return;
    const settings = state.settings;
    const provider = settings.provider;
    const apiKey = (settings.apiKeys && settings.apiKeys[provider]) || '';
    if (!apiKey) {
      openChat();
      openConfig(true);
      toast('err', 'مفتاح API مطلوب', 'أدخل مفتاح ' + providerById(provider).name + ' ثم اضغط جلب المودلات.');
      return;
    }
    const keyType = (settings.keyTypes && settings.keyTypes[provider]) || 'auto';
    const run = ++state.catalogRun;
    state.catalogBusy = true;
    state.catalog = {provider, loading:true, keyType};
    qsa('[data-ai-fetch-models]').forEach(button => { button.disabled = true; });
    renderModelResults();
    try {
      const data = await aiRequest('/api/ai/models', {provider, apiKey, keyType});
      if (run !== state.catalogRun) return;
      if (!data.ok) throw new Error(data.error || 'لم تنجح عملية جلب المودلات');
      state.catalog = Object.assign({provider}, data);
    } catch (error) {
      if (run === state.catalogRun) state.catalog = {provider, error:String(error.message || error)};
    } finally {
      if (run === state.catalogRun) {
        state.catalogBusy = false;
        qsa('[data-ai-fetch-models]').forEach(button => { button.disabled = false; });
        renderModelResults();
      }
    }
  }
  function bindConfig(container) {
    container.addEventListener('input', event => {
      const field = event.target && event.target.getAttribute('data-ai-field');
      if (!field) return;
      if (field === 'provider') {
        const old = state.settings.provider;
        state.settings.provider = event.target.value;
        if (!state.settings.model || state.settings.model === providerById(old).default_model) {
          state.settings.model = providerById(state.settings.provider).default_model || '';
        }
        invalidateCatalog(); renderConfig();
      } else if (field === 'apiKey') {
        state.settings.apiKeys = state.settings.apiKeys || {};
        state.settings.apiKeys[state.settings.provider] = event.target.value;
        invalidateCatalog();
      } else if (field === 'keyType') {
        state.settings.keyTypes = state.settings.keyTypes || {};
        state.settings.keyTypes[state.settings.provider] = event.target.value;
        invalidateCatalog();
      } else if (field === 'model') state.settings.model = event.target.value;
    });
    container.addEventListener('change', event => {
      const field = event.target && event.target.getAttribute('data-ai-field');
      if (field === 'provider') renderConfig();
      if (field === 'keyType' && state.settings) {
        const value = event.target.value;
        const current = (state.settings.keyTypes && state.settings.keyTypes[state.settings.provider]) || 'auto';
        if (value !== current) {
          state.settings.keyTypes = state.settings.keyTypes || {};
          state.settings.keyTypes[state.settings.provider] = value;
          invalidateCatalog();
        }
      }
    });
    container.addEventListener('click', async event => {
      const toggle = event.target.closest('[data-ai-toggle-key]');
      if (toggle) {
        const input = toggle.parentElement.querySelector('input');
        if (input) input.type = input.type === 'password' ? 'text' : 'password';
        return;
      }
      const modelButton = event.target.closest('[data-ai-model-id]');
      if (modelButton) {
        const id = modelButton.getAttribute('data-ai-model-id');
        const model = (state.catalog && state.catalog.models || []).find(item => item.id === id);
        if (!model || model.supportsChat === false) { toast('err', 'النموذج غير متاح للمحادثة', 'اختر نموذجًا يدعم GenerateContent/Chat Completions.'); return; }
        state.settings.model = id; syncConfigFields();
        toast('ok', 'تم اختيار النموذج', 'اضغط حفظ محلي لتثبيت الاختيار.');
        return;
      }
      if (event.target.closest('[data-ai-fetch-models]')) { await fetchModels(); return; }
      if (event.target.closest('[data-ai-save]')) {
        if (persistSettings()) { syncConfigFields(); toast('ok', 'تم الحفظ محليًا', 'يمكنك الآن استخدام ' + providerById(state.settings.provider).name); }
      }
      if (event.target.closest('[data-ai-clear]')) {
        const ok = typeof pyraDialog === 'function' ? await pyraDialog({title:'مسح المفتاح', message:'سيُمسح مفتاح ' + providerById(state.settings.provider).name + ' من هذا الجهاز.', input:false, okText:'مسح'}) : true;
        if (!ok) return;
        if (state.settings.apiKeys) delete state.settings.apiKeys[state.settings.provider];
        invalidateCatalog(); persistSettings(); renderConfig();
      }
    });
  }
  function refreshProviderConfig() {
    // Provider metadata arrives asynchronously. Patch only the options and links;
    // replacing the whole panel can erase a key being typed or steal focus.
    qsa('[data-ai-config]').forEach(container => {
      const select = container.querySelector('[data-ai-field="provider"]');
      if (select) {
        select.innerHTML = providerOptionsMarkup();
        select.value = state.settings.provider;
      }
      const keyType = container.querySelector('[data-ai-field="keyType"]');
      if (keyType) keyType.value = (state.settings.keyTypes && state.settings.keyTypes[state.settings.provider]) || 'auto';
      const links = container.querySelector('.ai-provider-links');
      if (links) links.innerHTML = providerLinksMarkup();
    });
    const provider = providerById(state.settings.provider);
    if (state.els.providerLabel) state.els.providerLabel.textContent = provider.name + ' · ' + (state.settings.model || 'نموذج غير محدد');
  }
  async function loadProviders() {
    if (state.providersLoaded) return;
    state.providersLoaded = true;
    try {
      const response = await fetch('/api/ai/providers');
      const data = await response.json();
      if (data.ok && Array.isArray(data.providers) && data.providers.length) {
        state.providers = data.providers;
        refreshProviderConfig();
      }
    } catch (_) { state.providersLoaded = false; }
  }

  function formatDate(ms) {
    try { return new Date(ms || Date.now()).toLocaleString('ar-EG', {month:'short', day:'numeric', hour:'2-digit', minute:'2-digit'}); }
    catch (_) { return ''; }
  }
  function renderHistory() {
    const list = state.els.historyList;
    if (!list) return;
    list.innerHTML = '';
    if (!state.chats.length) {
      const empty = document.createElement('div'); empty.className = 'ai-history-empty'; empty.textContent = 'لا توجد محادثات سابقة بعد.'; list.appendChild(empty); return;
    }
    state.chats.forEach(chat => {
      const row = document.createElement('div'); row.className = 'ai-history-item';
      const open = document.createElement('button'); open.type = 'button'; open.className = 'ai-history-open' + (state.current && state.current.id === chat.id ? ' active' : '');
      const title = document.createElement('b'); title.textContent = chat.title || 'محادثة'; title.title = chat.title || '';
      const date = document.createElement('small'); date.textContent = formatDate(chat.updatedAt || chat.createdAt);
      open.appendChild(title); open.appendChild(date); open.addEventListener('click', () => { state.current = chat; toggleHistory(false); renderAll(); });
      const del = document.createElement('button'); del.type = 'button'; del.className = 'ai-history-delete'; del.title = 'حذف المحادثة'; del.textContent = '×';
      del.addEventListener('click', async () => {
        const ok = typeof pyraDialog === 'function' ? await pyraDialog({title:'حذف المحادثة', message:'سيُحذف سجل هذه المحادثة محليًا.', input:false, okText:'حذف', danger:true}) : true;
        if (!ok) return;
        state.chats = state.chats.filter(c => c.id !== chat.id);
        if (state.current && state.current.id === chat.id) state.current = null;
        persistChats(); ensureChat(); renderAll();
      });
      row.appendChild(open); row.appendChild(del); list.appendChild(row);
    });
  }

  function callInfo(call, index) {
    const fn = call && call.function && typeof call.function === 'object' ? call.function : (call || {});
    let args = fn.arguments !== undefined ? fn.arguments : (fn.args !== undefined ? fn.args : {});
    if (typeof args === 'string') { try { args = JSON.parse(args); } catch (_) {} }
    return {id:String((call && call.id) || fn.id || ('call_' + index)), name:String(fn.name || ''), arguments:args};
  }
  function normalizeAssistant(raw) {
    raw = raw || {};
    const calls = (Array.isArray(raw.tool_calls) ? raw.tool_calls : []).map(callInfo).filter(c => c.name);
    let content = raw.content;
    if (content == null) content = '';
    if (typeof content !== 'string') content = String(content);
    return {role:'assistant', content, tool_calls:calls};
  }
  function appendTextWithCode(parent, text) {
    const source = String(text || '');
    const re = /```([^\n]*)\n([\s\S]*?)```/g;
    let last = 0, match;
    while ((match = re.exec(source))) {
      if (match.index > last) parent.appendChild(document.createTextNode(source.slice(last, match.index)));
      const pre = document.createElement('pre'); pre.className = 'ai-inline-code';
      const code = document.createElement('code'); code.textContent = match[2]; pre.appendChild(code); parent.appendChild(pre);
      last = re.lastIndex;
    }
    if (last < source.length) parent.appendChild(document.createTextNode(source.slice(last)));
  }
  function openArtifact(path, content) {
    closeChat();
    const name = String(path || '');
    if (!name) return;
    (async () => {
      try {
        const response = await fetch('/api/file?ws=' + encodeURIComponent(currentWorkspace()) + '&name=' + encodeURIComponent(name));
        const data = await response.json();
        if (data.ok && (content == null || data.content === content) && typeof openFile === 'function') {
          await openFile(name); return;
        }
      } catch (_) {}
      try {
        currentFile = name;
        editor.setValue(content == null ? '' : String(content));
        dirty = true;
        ensureOpenTab(name); syncCrumbs(); renderOpenTabs();
        if (typeof refreshFiles === 'function') refreshFiles();
        toast('warn', 'معاينة الملف', 'هذا محتوى مقترح غير محفوظ. اضغط حفظ عندما تريد تنفيذه.');
      } catch (error) { toast('err', 'تعذّر فتح المعاينة', String(error)); }
    })();
  }
  function addWritePreview(parent, call) {
    const info = callInfo(call, 0);
    if (info.name !== 'write_file' || !info.arguments || typeof info.arguments !== 'object') return;
    const path = info.arguments.path, content = info.arguments.content;
    if (!path || typeof content !== 'string') return;
    const card = document.createElement('div'); card.className = 'ai-code-preview'; card.tabIndex = 0; card.setAttribute('role', 'button');
    card.setAttribute('aria-label', 'افتح معاينة ' + path);
    const head = document.createElement('div'); head.className = 'ai-code-preview-head';
    const title = document.createElement('span'); title.textContent = 'معاينة الكود · ' + path;
    const hint = document.createElement('span'); hint.textContent = 'افتح في المحرر';
    head.appendChild(title); head.appendChild(hint);
    const pre = document.createElement('pre'); pre.textContent = content;
    card.appendChild(head); card.appendChild(pre);
    card.addEventListener('click', () => openArtifact(path, content));
    card.addEventListener('keydown', event => { if (event.key === 'Enter' || event.key === ' ') { event.preventDefault(); openArtifact(path, content); } });
    parent.appendChild(card);
  }
  function renderMessages() {
    const box = state.els.messages;
    if (!box) return;
    box.innerHTML = '';
    const chat = ensureChat();
    if (!chat.messages.length) {
      const welcome = document.createElement('div'); welcome.className = 'ai-welcome';
      welcome.innerHTML = '<div class="ai-welcome-icon">' + STAR_SVG + '</div><h2>كيف أساعدك في Python اليوم؟</h2><p>اسألني عن ملف x.py، أو اطلب إصلاح خطأ، أو إنشاء برنامج. سأستخدم دليل مشروعك ولا أفترض وجود ملفات أو APIs.</p>';
      const suggestions = document.createElement('div'); suggestions.className = 'ai-suggestions';
      ['ابحث عن x.py في المشروع', 'افحص main.py وأصلح أخطاءه', 'أنشئ برنامج calculator.py'].forEach(text => {
        const button = document.createElement('button'); button.type = 'button'; button.textContent = text;
        button.addEventListener('click', () => { state.els.input.value = text; sendAIMessage(); }); suggestions.appendChild(button);
      });
      welcome.appendChild(suggestions); box.appendChild(welcome); return;
    }
    chat.messages.forEach(message => {
      if (message.role === 'tool') {
        let result = {}; try { result = JSON.parse(message.content || '{}'); } catch (_) {}
        const line = document.createElement('div'); line.className = 'ai-tool-line' + (result.ok === false ? ' err' : '');
        const dot = document.createElement('span'); dot.className = 'ai-tool-dot';
        const label = document.createElement('span'); label.textContent = (TOOL_LABELS[message.name] || message.name || 'أداة') + (result.ok === false ? ' · فشل' : ' · تم');
        line.appendChild(dot); line.appendChild(label); box.appendChild(line); return;
      }
      const item = document.createElement('div'); item.className = 'ai-message ' + (message.role === 'error' ? 'error' : message.role === 'user' ? 'user' : 'assistant');
      const label = document.createElement('span'); label.className = 'ai-message-label'; label.textContent = message.role === 'user' ? 'أنت' : message.role === 'error' ? 'تنبيه' : 'PyMo AI';
      item.appendChild(label);
      const content = document.createElement('div'); appendTextWithCode(content, message.content || ''); item.appendChild(content);
      if (message.role === 'assistant') (message.tool_calls || []).forEach(call => addWritePreview(item, call));
      box.appendChild(item);
    });
    box.scrollTop = box.scrollHeight;
  }
  function renderAll() { renderHistory(); renderMessages(); syncConfigFields(); }

  function setStatus(text, busy) {
    const el = state.els.status; if (!el) return;
    el.className = 'ai-status' + (busy ? ' busy' : '');
    el.innerHTML = busy ? '<span class="ai-spinner"></span><span></span>' : '<span></span>';
    el.lastElementChild.textContent = text || 'جاهز';
  }
  async function aiRequest(path, body) {
    const response = await fetch(path, {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify(body)});
    let data; try { data = await response.json(); } catch (_) { data = {ok:false, error:'استجابة خادم غير صالحة'}; }
    if (!response.ok && !data.approval_required) {
      const error = new Error(data.error || ('فشل الطلب (' + response.status + ')')); error.data = data; throw error;
    }
    return data;
  }
  function settlePending(value) {
    const pending = state.pendingApproval;
    if (!pending) return;
    state.pendingApproval = null;
    state.els.approval.hidden = true;
    if (value === false) {
      fetch('/api/ai/approve', {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify({approval_id:pending.id, confirmed:false})}).catch(() => {});
    }
    pending.resolve(value);
  }
  function askApproval(request, args) {
    return new Promise(resolve => {
      const modal = state.els.approval;
      state.els.approvalTitle.textContent = 'تأكيد العملية الحساسة';
      state.els.approvalOperation.textContent = request.operation || 'عملية حساسة طلبها الوكيل';
      state.els.approvalWarning.textContent = 'لم يتم تنفيذ أي شيء بعد. راجع العملية بالضبط ثم اختر تأكيد.';
      state.els.approvalCode.hidden = true; state.els.approvalCode.textContent = '';
      if (request.tool === 'write_file' && args && typeof args.content === 'string') {
        state.els.approvalCode.hidden = false; state.els.approvalCode.textContent = String(args.path || '') + '\n\n' + args.content;
      }
      state.pendingApproval = {id:request.approval_id, resolve};
      modal.hidden = false;
      const done = value => { document.removeEventListener('keydown', onKey); settlePending(value); };
      const onKey = event => { if (event.key === 'Escape') { event.preventDefault(); done(false); } };
      state.els.approvalCancel.onclick = () => done(false);
      state.els.approvalConfirm.onclick = () => done(true);
      modal.onclick = event => { if (event.target === modal) done(false); };
      document.addEventListener('keydown', onKey);
      setTimeout(() => state.els.approvalCancel.focus(), 30);
    });
  }
  async function executeAITool(call) {
    const info = callInfo(call, 0);
    if (!info.name) return {ok:false, error:'اسم الأداة غير موجود'};
    if (!info.arguments || typeof info.arguments !== 'object' || Array.isArray(info.arguments)) return {ok:false, error:'معاملات الأداة ليست JSON object صالحًا'};
    let initial;
    try { initial = await aiRequest('/api/ai/tool', {workspace:currentWorkspace(), tool:info.name, args:info.arguments}); }
    catch (error) { return {ok:false, error:error.message}; }
    if (initial.approval_required) {
      const approved = await askApproval(Object.assign({tool:info.name}, initial), info.arguments);
      if (!approved) return {ok:false, cancelled:true, error:'ألغى المستخدم العملية؛ لم يتم تنفيذها'};
      try { return await aiRequest('/api/ai/approve', {approval_id:initial.approval_id, confirmed:true}); }
      catch (error) { return {ok:false, error:error.message}; }
    }
    return initial;
  }
  function cancelAgent() {
    state.run += 1; state.busy = false;
    if (state.pendingApproval) settlePending(false);
    setStatus('جاهز', false);
  }
  async function agentLoop(chat, run) {
    for (let step = 0; step < 10; step += 1) {
      if (run !== state.run) return;
      setStatus(step ? 'يفكر في نتائج الأدوات…' : 'يفكر…', true);
      const settings = state.settings;
      const data = await aiRequest('/api/ai/chat', {
        provider:settings.provider, model:settings.model, apiKey:(settings.apiKeys && settings.apiKeys[settings.provider]) || '',
        messages:chat.messages, workspace:currentWorkspace()
      });
      if (run !== state.run) return;
      if (!data.ok || !data.message) throw new Error(data.error || 'لم يستجب مزود AI');
      const assistant = normalizeAssistant(data.message);
      chat.messages.push(assistant); chat.updatedAt = Date.now(); persistChats(); renderMessages();
      const calls = assistant.tool_calls || [];
      if (!calls.length) return;
      for (let i = 0; i < calls.length; i += 1) {
        if (run !== state.run) return;
        const info = callInfo(calls[i], i);
        setStatus('ينفذ ' + (TOOL_LABELS[info.name] || info.name) + '…', true);
        const result = await executeAITool(calls[i]);
        if (run !== state.run) return;
        chat.messages.push({role:'tool', tool_call_id:info.id, name:info.name,
          content:typeof result === 'string' ? result : JSON.stringify(result)});
        chat.updatedAt = Date.now(); persistChats(); renderMessages();
      }
    }
    throw new Error('وصل الوكيل إلى حد خطوات الأدوات. راجع الطلب وقسّمه إلى خطوات أصغر.');
  }
  async function sendAIMessage(text) {
    if (state.busy) return;
    const input = state.els.input;
    const content = String(text !== undefined ? text : (input.value || '')).trim();
    if (!content) return;
    const s = state.settings;
    if (!s.model || !(s.apiKeys && s.apiKeys[s.provider])) {
      openConfig(true); setStatus('أدخل نموذجًا ومفتاح API في الإعدادات', false); return;
    }
    const chat = ensureChat(); const run = ++state.run; state.busy = true;
    chat.messages.push({role:'user', content}); chat.updatedAt = Date.now();
    if (chat.title === 'محادثة جديدة') chat.title = content.length > 46 ? content.slice(0, 46) + '…' : content;
    input.value = ''; persistChats(); renderAll(); setStatus('يفكر…', true);
    try { await agentLoop(chat, run); }
    catch (error) {
      if (run === state.run) {
        chat.messages.push({role:'error', content:String(error.message || error)});
        chat.updatedAt = Date.now(); persistChats(); renderMessages();
      }
    } finally {
      if (run === state.run) { state.busy = false; setStatus('جاهز', false); }
    }
  }

  function createOverlay() {
    const chat = document.createElement('div'); chat.className = 'ai-chat'; chat.id = 'aiChat'; chat.hidden = true; chat.setAttribute('role', 'dialog'); chat.setAttribute('aria-label', 'محادثة PyMo AI');
    chat.innerHTML =
      '<header class="ai-header"><div class="ai-header-left">' +
        '<button type="button" class="btn icon ghost" id="aiBack" title="العودة إلى IDE" aria-label="العودة إلى IDE">' + BackSVG + '</button>' +
        '<button type="button" class="btn icon ghost" id="aiHistoryBtn" title="سجل المحادثات" aria-label="سجل المحادثات">' + HistorySVG + '</button>' +
      '</div><div class="ai-title"><strong>PyMo AI</strong><small id="aiProviderLabel">إعداد المزود</small></div>' +
      '<div class="ai-header-right"><button type="button" class="btn icon ghost" id="aiNewChat" title="محادثة جديدة" aria-label="محادثة جديدة">' + PlusSVG + '</button><button type="button" class="btn icon ghost" id="aiConfigBtn" title="إعدادات AI" aria-label="إعدادات AI">' + SettingsSVG + '</button></div></header>' +
      '<div class="ai-chat-body"><div class="ai-history-backdrop" id="aiHistoryBackdrop" hidden></div><aside class="ai-history" id="aiHistory" aria-label="سجل المحادثات"><div class="ai-history-head"><strong>المحادثات</strong><button type="button" class="btn icon ghost" id="aiHistoryNew" title="محادثة جديدة">' + PlusSVG + '</button></div><div class="ai-history-list" id="aiHistoryList"></div></aside>' +
      '<section class="ai-config-panel" id="aiConfigPanel" hidden><div data-ai-config id="aiConfigBody"></div></section><div class="ai-messages" id="aiMessages" aria-live="polite"></div><div class="ai-status" id="aiStatus">جاهز</div></div>' +
      '<form class="ai-composer" id="aiComposer"><textarea id="aiInput" rows="1" placeholder="اسأل PyMo AI عن مشروعك…" aria-label="رسالة إلى AI"></textarea><button type="button" class="btn icon ghost" id="aiStop" title="إيقاف" aria-label="إيقاف">■</button><button type="submit" class="btn btn-run" id="aiSend" title="إرسال" aria-label="إرسال">' + SendSVG + '</button></form>';
    document.body.appendChild(chat);
    const approval = document.createElement('div'); approval.className = 'ai-approval'; approval.id = 'aiApproval'; approval.hidden = true;
    approval.innerHTML = '<div class="ai-approval-card" role="alertdialog" aria-modal="true" aria-labelledby="aiApprovalTitle"><h3 id="aiApprovalTitle">تأكيد العملية الحساسة</h3><p class="ai-approval-operation" id="aiApprovalOperation"></p><p class="ai-approval-warning" id="aiApprovalWarning"></p><pre id="aiApprovalCode" hidden></pre><div class="ai-approval-actions"><button type="button" class="btn" id="aiApprovalCancel">إلغاء</button><button type="button" class="btn btn-run danger" id="aiApprovalConfirm">نعم، نفّذ العملية</button></div></div>';
    document.body.appendChild(approval);
    state.els = {chat, history:qs('#aiHistory', chat), historyBackdrop:qs('#aiHistoryBackdrop', chat), historyList:qs('#aiHistoryList', chat),
      config:qs('#aiConfigPanel', chat), messages:qs('#aiMessages', chat), status:qs('#aiStatus', chat), input:qs('#aiInput', chat),
      providerLabel:qs('#aiProviderLabel', chat), approval, approvalTitle:qs('#aiApprovalTitle', approval), approvalOperation:qs('#aiApprovalOperation', approval),
      approvalWarning:qs('#aiApprovalWarning', approval), approvalCode:qs('#aiApprovalCode', approval), approvalCancel:qs('#aiApprovalCancel', approval), approvalConfirm:qs('#aiApprovalConfirm', approval)};
  }
  function init() {
    if (state.initialized) return;
    state.initialized = true;
    createOverlay();
    state.settings = loadSettings(); state.chats = loadChats(); ensureChat();
    qsa('[data-ai-config]').forEach(bindConfig); renderConfig();
    const openButton = document.getElementById('btnAI'); if (openButton) openButton.addEventListener('click', () => openChat());
    const settingsOpen = document.getElementById('btnOpenAIChat'); if (settingsOpen) settingsOpen.addEventListener('click', () => openChat());
    const settingsConfig = document.getElementById('btnAIConfig'); if (settingsConfig) settingsConfig.addEventListener('click', () => { openChat(); setTimeout(() => openConfig(true), 80); });
    qs('#aiBack', state.els.chat).addEventListener('click', closeChat);
    qs('#aiHistoryBtn', state.els.chat).addEventListener('click', () => toggleHistory());
    qs('#aiHistoryBackdrop', state.els.chat).addEventListener('click', () => toggleHistory(false));
    qs('#aiNewChat', state.els.chat).addEventListener('click', newChat);
    qs('#aiHistoryNew', state.els.chat).addEventListener('click', () => { newChat(); toggleHistory(false); });
    qs('#aiConfigBtn', state.els.chat).addEventListener('click', () => openConfig());
    qs('#aiComposer', state.els.chat).addEventListener('submit', event => { event.preventDefault(); sendAIMessage(); });
    qs('#aiStop', state.els.chat).addEventListener('click', cancelAgent);
    state.els.input.addEventListener('keydown', event => { if (event.key === 'Enter' && !event.shiftKey && !event.isComposing) { event.preventDefault(); sendAIMessage(); } });
    const previousBack = window.__pyraHandleNativeBack;
    window.__pyraHandleNativeBack = function () {
      if (!state.els.approval.hidden) { settlePending(false); return true; }
      if (!state.els.chat.hidden) { closeChat(); return true; }
      return previousBack ? previousBack() : false;
    };
    renderAll(); setStatus('جاهز', false);
    window.PyraAI = {openChat, closeChat, newChat, openConfig, sendMessage:sendAIMessage, openArtifact, fetchModels};
  }
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', init);
  else init();
})();
