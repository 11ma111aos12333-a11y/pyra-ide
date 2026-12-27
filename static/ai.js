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
    run_file:'تشغيل ملف', install_package:'تثبيت/ترقية حزم', uninstall_package:'إلغاء تثبيت حزمة',
    list_skills:'قائمة المهارات', read_skill:'قراءة مهارة', import_skill:'استيراد مهارة',
    detect_dependencies:'فحص المكتبات الناقصة'
  };
  const STAR_SVG = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="m12 3 2.7 5.5 6.1.9-4.4 4.3 1 6.1-5.4-2.9-5.4 2.9 1-6.1-4.4-4.3 6.1-.9L12 3Z"/><path d="m12 7 .8 1.7 1.9.3-1.4 1.3.3 1.9-1.6-.9-1.6.9.3-1.9-1.4-1.3 1.9-.3L12 7Z"/></svg>';
  const BackSVG = '<svg class="ic" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M19 12H5"/><path d="m12 19-7-7 7-7"/></svg>';
  const HistorySVG = '<svg class="ic" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M3 12a9 9 0 1 0 3-6.7L3 8"/><path d="M3 3v5h5"/><path d="M12 7v5l3 2"/></svg>';
  const PlusSVG = '<svg class="ic" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"><path d="M12 5v14M5 12h14"/></svg>';
  const SettingsSVG = '<svg class="ic" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="12" r="3"/><path d="M19.4 15a1.65 1.65 0 0 0 .33 1.82l.06.06a2 2 0 1 1-2.83 2.83l-.06-.06a1.65 1.65 0 0 0-1.82-.33 1.65 1.65 0 0 0-1 1.51V21h-4v-.09a1.65 1.65 0 0 0-1-1.51 1.65 1.65 0 0 0-1.82.33l-.06.06a2 2 0 1 1-2.83-2.83l.06-.06a1.65 1.65 0 0 0 .33-1.82 1.65 1.65 0 0 0-1.51-1H3v-4h.09a1.65 1.65 0 0 0 1.51-1 1.65 1.65 0 0 0-.33-1.82l-.06-.06a2 2 0 1 1 2.83-2.83l.06.06a1.65 1.65 0 0 0 1.82.33h.01a1.65 1.65 0 0 0 1-1.51V3h4v.09a1.65 1.65 0 0 0 1 1.51h.01a1.65 1.65 0 0 0 1.82-.33l.06-.06a2 2 0 1 1 2.83 2.83l-.06.06a1.65 1.65 0 0 0-.33 1.82v.01a1.65 1.65 0 0 0 1.51 1H21v4h-.09a1.65 1.65 0 0 0-1.51 1Z"/></svg>';
  const SendSVG = '<svg class="ic" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="m22 2-7 20-4-9-9-4 20-7Z"/><path d="M22 2 11 13"/></svg>';
  const SkillSVG = '<svg class="ic" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M9 3h6v4a2 2 0 1 0 4 0h2v6h-4a2 2 0 1 0 0 4h4v4h-6v-4a2 2 0 1 0-4 0v4H3v-6h4a2 2 0 1 0 0-4H3V7h6V3Z"/></svg>';

  const state = {
    providers: FALLBACK_PROVIDERS.slice(), settings: null, chats: [], current: null,
    busy: false, run: 0, pendingApproval: null, els: {}, initialized: false,
    providersLoaded: false, catalog: null, catalogBusy: false, catalogRun: 0,
    skills: [], skillsLoaded: false, skillsOpen: false, activeActivity: null, editingSkillId: null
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
      if (Array.isArray(raw)) return raw.filter(c => c && c.id && Array.isArray(c.messages)).slice(0, 40).map(chat => Object.assign({}, chat, {
        workspace: chat.workspace || 'my_workspace',
        activities: Array.isArray(chat.activities) ? chat.activities.slice(-30) : []
      }));
    } catch (_) {}
    return [];
  }
  function persistChats() {
    try {
      state.chats = state.chats.slice(0, 40).map(c => Object.assign({}, c, {
        messages:(c.messages || []).slice(-120), activities:(c.activities || []).slice(-30)
      }));
      localStorage.setItem(CHATS_KEY, JSON.stringify(state.chats));
    } catch (_) { /* A full storage quota must not stop the editor. */ }
  }
  function currentWorkspace() {
    try { return typeof WS !== 'undefined' ? WS : 'my_workspace'; } catch (_) { return 'my_workspace'; }
  }
  function newChat() {
    cancelAgent();
    const now = Date.now();
    const chat = {id:uid(), title:'محادثة جديدة', messages:[], activities:[], workspace:currentWorkspace(), createdAt:now, updatedAt:now};
    state.chats.unshift(chat); state.current = chat; persistChats(); renderAll();
    if (state.els.input) state.els.input.focus();
    return chat;
  }
  function ensureChat() {
    if (!state.current || !state.chats.some(c => c.id === state.current.id)) {
      if (state.chats.length) state.current = state.chats[0];
      else return newChat();
    }
    if (!Array.isArray(state.current.activities)) state.current.activities = [];
    if (!state.current.workspace) state.current.workspace = currentWorkspace();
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
    renderAll(); loadProviders(); loadSkills();
    setTimeout(() => { try { state.els.input.focus(); } catch (_) {} }, 60);
  }
  function closeChat() {
    cancelAgent();
    state.els.chat.hidden = true;
    state.els.history.classList.remove('open');
    state.els.historyBackdrop.hidden = true;
    state.els.config.hidden = true;
    if (state.els.skills) state.els.skills.hidden = true;
    state.skillsOpen = false;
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
    if (show) {
      renderConfig(); toggleHistory(false);
      if (state.els.skills) state.els.skills.hidden = true;
      if (state.els.skillsBtn) state.els.skillsBtn.setAttribute('aria-expanded', 'false');
      state.skillsOpen = false;
    }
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
    const calls = (Array.isArray(raw.tool_calls) ? raw.tool_calls : []).map((call, index) => callInfo(call, index)).filter(c => c.name);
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
  function showArtifactInEditor(name, text, saved) {
    // A proposed AI file is intentionally dirty.  The caller has already dealt
    // with any unsaved editor contents; never silently discard those edits.
    if (dirty && currentFile) return false;
    currentFile = name;
    editor.setValue(String(text == null ? '' : text));
    dirty = !saved;
    if (typeof syncDirty === 'function') syncDirty(dirty);
    if (typeof editor.clearHistory === 'function') editor.clearHistory();
    if (typeof ensureOpenTab === 'function') ensureOpenTab(name);
    if (typeof syncCrumbs === 'function') syncCrumbs();
    if (typeof renderOpenTabs === 'function') renderOpenTabs();
    // A new draft is not in /api/files yet; refreshing now would remove its tab.
    if (saved && typeof refreshFiles === 'function') refreshFiles();
    if (typeof invalidateLocalCompletions === 'function' && /\.py$/i.test(name)) invalidateLocalCompletions();
    return true;
  }
  async function openArtifact(path, content, options) {
    const opts = options || {};
    const name = String(path || '').trim();
    if (!name) return false;
    const workspace = opts.workspace || currentWorkspace();
    try {
      // Protect unsaved work before switching projects or replacing the editor.
      if (dirty && currentFile) {
        const message = 'لديك تعديلات غير محفوظة في ' + currentFile + '\n\nهل تريد حفظها قبل فتح كود AI؟';
        let confirmed = false;
        if (typeof window.confirm === 'function') {
          confirmed = window.confirm(message);
        } else if (typeof pyraDialog === 'function') {
          confirmed = await pyraDialog({title:'حفظ التعديلات', message, input:false, okText:'حفظ وفتح'});
        }
        if (!confirmed) {
          toast('warn', 'لم يتم فتح الكود', 'احفظ تعديلاتك أولًا أو ألغِ العملية.');
          return false;
        }
        if (typeof saveFile !== 'function') throw new Error('حفظ الملف الحالي غير متاح');
        await saveFile(true);
        if (dirty) throw new Error('تعذّر حفظ الملف الحالي؛ لم يتم فتح كود AI');
      }
      if (workspace !== currentWorkspace() && typeof switchWorkspace === 'function') {
        await switchWorkspace(workspace);
        if (workspace !== currentWorkspace()) throw new Error('تعذّر تبديل مشروع الملف');
      }
      let savedText = null;
      if (opts.run && content != null) {
        // Run is an explicit save-and-execute action.  Opening a preview never
        // writes the proposed content to disk.
        const response = await fetch('/api/file', {
          method:'POST', headers:{'Content-Type':'application/json'},
          body:JSON.stringify({ws:workspace, name, content:String(content)})
        });
        const data = await response.json();
        if (!response.ok || !data.ok) throw new Error(data.error || 'تعذّر حفظ الملف');
        savedText = String(content);
      } else if (content == null || opts.saved === true) {
        const response = await fetch('/api/file?ws=' + encodeURIComponent(workspace) + '&name=' + encodeURIComponent(name));
        const data = await response.json();
        if (data.ok) savedText = String(data.content || '');
        else if (content == null || opts.saved === true) throw new Error(data.error || 'الملف غير موجود');
      }
      const text = savedText != null ? savedText : String(content || '');
      const saved = savedText != null;
      if (!showArtifactInEditor(name, text, saved)) {
        toast('warn', 'لديك تعديلات غير محفوظة', 'احفظ الملف الحالي أولًا ثم أعد فتح كود AI.');
        return false;
      }
      closeChat();
      if (opts.run) {
        if (typeof runCode !== 'function') throw new Error('زر التشغيل غير متاح في هذه الصفحة');
        toast('ok', 'الكود جاهز', 'جارٍ تشغيل ' + name, 1800);
        await runCode();
      } else {
        toast(saved ? 'ok' : 'warn', saved ? 'تم فتح الملف' : 'معاينة الكود',
          saved ? name + ' — جاهز لزر Run' : 'محتوى AI غير محفوظ؛ اضغط حفظ أو Run عندما تريد.', 3000);
      }
      return true;
    } catch (error) {
      toast('err', 'تعذّر فتح كود AI', String(error && error.message || error));
      return false;
    }
  }
  function parseToolResult(message) {
    try { return JSON.parse(message && message.content || '{}'); } catch (_) { return {}; }
  }
  function actionButton(label, className, handler) {
    const button = document.createElement('button');
    button.type = 'button'; button.className = 'ai-card-action ' + (className || '');
    button.textContent = label;
    button.addEventListener('click', event => {
      event.preventDefault(); event.stopPropagation();
      Promise.resolve().then(handler).catch(error => toast('err', 'تعذّرت العملية', String(error && error.message || error)));
    });
    return button;
  }
  function addArtifactPreview(parent, path, content, options) {
    const opts = options || {};
    if (!path) return;
    const workspace = opts.workspace || currentWorkspace();
    const card = document.createElement('div'); card.className = 'ai-code-preview'; card.tabIndex = 0;
    card.setAttribute('role', 'group'); card.setAttribute('aria-label', 'كود AI · ' + path);
    const head = document.createElement('div'); head.className = 'ai-code-preview-head';
    const title = document.createElement('span'); title.textContent = (opts.title || 'كود AI') + ' · ' + path;
    const hint = document.createElement('span'); hint.textContent = 'جاهز للمحرر';
    head.appendChild(title); head.appendChild(hint);
    const pre = document.createElement('pre');
    pre.textContent = content == null ? 'الملف محفوظ في المشروع — افتحه لعرض محتواه.' : String(content).slice(0, 16000) + (String(content).length > 16000 ? '\n…' : '');
    const actions = document.createElement('div'); actions.className = 'ai-card-actions';
    actions.appendChild(actionButton('افتح في المحرر', 'primary', () => openArtifact(path, content, {workspace, saved:opts.saved})));
    if (String(path).endsWith('.py') && opts.run !== false) {
      actions.appendChild(actionButton(opts.runLabel || 'تشغيل', 'run', () => openArtifact(path, content, {workspace, run:true, saved:opts.saved})));
    }
    card.appendChild(head); card.appendChild(pre); card.appendChild(actions);
    if (opts.output) {
      const output = document.createElement('pre'); output.className = 'ai-tool-output';
      output.textContent = String(opts.output).slice(-6000); card.appendChild(output);
    }
    card.addEventListener('click', event => { if (!event.target.closest('button')) openArtifact(path, content, {workspace, saved:opts.saved}); });
    card.addEventListener('keydown', event => {
      if ((event.key === 'Enter' || event.key === ' ') && !event.target.closest('button')) {
        event.preventDefault(); openArtifact(path, content, {workspace, saved:opts.saved});
      }
    });
    parent.appendChild(card);
  }
  function addWritePreview(parent, call, workspace, saved) {
    const info = callInfo(call, 0);
    if (info.name !== 'write_file' || !info.arguments || typeof info.arguments !== 'object') return;
    const path = info.arguments.path, content = info.arguments.content;
    if (!path || typeof content !== 'string') return;
    addArtifactPreview(parent, path, content, {workspace, title:'معاينة الكود', saved:!!saved});
  }
  async function installPackageFromAI(packageName, workspace) {
    const chat = ensureChat();
    const activity = upsertActivity(chat, {kind:'installing', title:'يثبّت ' + packageName,
      detail:'بانتظار تنفيذ pip', status:'running', packages:[packageName], workspace});
    state.activeActivity = activity.id;
    try {
      let result;
      if (typeof installPipPackages === 'function') {
        const installed = await new Promise(resolve => {
          try { installPipPackages([packageName], ok => resolve(ok === true)); }
          catch (error) { resolve(false); }
        });
        result = {ok:installed, error:installed ? '' : 'فشل pip أو لم يكتمل التثبيت'};
      } else {
        result = await executeAITool({function:{name:'install_package', arguments:{packages:[packageName]}}}, workspace);
      }
      upsertActivity(chat, {id:activity.id, status:result.ok === false ? 'error' : 'done',
        detail:result.ok === false ? (result.error || 'فشل التثبيت') : 'اكتمل التثبيت', packages:[packageName], workspace});
      if (result.ok !== false) {
        if (typeof refreshCompletions === 'function') refreshCompletions();
        if (typeof checkMissingImports === 'function') checkMissingImports();
        loadSkills();
        toast('ok', 'تم التثبيت', packageName);
      } else toast('err', 'فشل التثبيت', result.error || packageName);
      return result;
    } catch (error) {
      upsertActivity(chat, {id:activity.id, status:'error', detail:String(error && error.message || error), packages:[packageName], workspace});
      throw error;
    }
  }
  function addDependencyPreview(parent, missing, workspace) {
    const items = Array.isArray(missing) ? missing : [];
    if (!items.length) return;
    const card = document.createElement('div'); card.className = 'ai-dependency-preview';
    const title = document.createElement('strong'); title.textContent = 'مكتبات مطلوبة وغير مثبتة'; card.appendChild(title);
    items.forEach(item => {
      const row = document.createElement('div'); row.className = 'ai-dependency-row';
      const label = document.createElement('span'); label.textContent = (item.package || item.module || item) + ' · ' + (item.module || '');
      row.appendChild(label);
      row.appendChild(actionButton('تثبيت', 'install', () => installPackageFromAI(item.package || item.module || item, workspace)));
      card.appendChild(row);
    });
    parent.appendChild(card);
  }
  function addToolCallPreview(parent, call, workspace, saved) {
    const info = callInfo(call, 0);
    if (info.name === 'write_file') addWritePreview(parent, call, workspace, saved);
    if (info.name === 'import_skill' && info.arguments) {
      const card = document.createElement('div'); card.className = 'ai-skill-preview';
      const title = document.createElement('strong'); title.textContent = 'مهارة جديدة · ' + (info.arguments.name || 'بدون اسم');
      const text = document.createElement('p'); text.textContent = info.arguments.instructions || '';
      card.appendChild(title); card.appendChild(text);
      if (info.arguments.content) {
        const reference = document.createElement('small');
        reference.textContent = 'مرجع إضافي: ' + String(info.arguments.content).slice(0, 500);
        card.appendChild(reference);
      }
      parent.appendChild(card);
    }
  }
  function addToolResultPreview(parent, message, workspace) {
    const result = parseToolResult(message);
    const name = message.name;
    if (name === 'read_file' && result.exists) addArtifactPreview(parent, result.path, null, {workspace, title:'ملف من المشروع'});
    if (name === 'run_file' && result.path) {
      addArtifactPreview(parent, result.path, null, {workspace, title:'نتيجة تشغيل AI', runLabel:'إعادة التشغيل', output:result.output});
      addDependencyPreview(parent, result.missing, workspace);
    }
    if (name === 'lint_file' && result.path) {
      addArtifactPreview(parent, result.path, null, {workspace, title:'ملف فحصه AI', run:false});
      addDependencyPreview(parent, result.missing, workspace);
    }
    if (name === 'detect_dependencies') {
      if (result.path) addArtifactPreview(parent, result.path, null, {workspace, title:'ملف فحص التبعيات', run:false});
      addDependencyPreview(parent, result.missing, workspace);
    }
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
        line.appendChild(dot); line.appendChild(label); box.appendChild(line);
        addToolResultPreview(box, message, chat.workspace || currentWorkspace());
        return;
      }
      const item = document.createElement('div'); item.className = 'ai-message ' + (message.role === 'error' ? 'error' : message.role === 'user' ? 'user' : 'assistant');
      const label = document.createElement('span'); label.className = 'ai-message-label'; label.textContent = message.role === 'user' ? 'أنت' : message.role === 'error' ? 'تنبيه' : 'PyMo AI';
      item.appendChild(label);
      const content = document.createElement('div'); appendTextWithCode(content, message.content || ''); item.appendChild(content);
      if (message.role === 'assistant') (message.tool_calls || []).forEach((call, index) => {
        const info = callInfo(call, index);
        const toolMessage = chat.messages.find(candidate => candidate.role === 'tool' && candidate.tool_call_id === info.id);
        const toolResult = toolMessage ? parseToolResult(toolMessage) : {};
        const saved = !!toolMessage && toolResult.ok !== false && !toolResult.cancelled;
        addToolCallPreview(item, call, chat.workspace || currentWorkspace(), saved);
      });
      box.appendChild(item);
    });
    box.scrollTop = box.scrollHeight;
  }
  function activityForTool(tool, args) {
    args = args && typeof args === 'object' ? args : {};
    if (tool === 'write_file') return {kind:'writing', title:args.path ? 'يكتب الكود في ' + args.path : 'يكتب الكود'};
    if (tool === 'read_file' || tool === 'search_files' || tool === 'list_files' || tool === 'find_file') return {kind:'reading', title:'يقرأ الكود ويبحث في المشروع'};
    if (tool === 'lint_file') return {kind:'linting', title:'يفحص أخطاء الكود'};
    if (tool === 'run_file') return {kind:'running', title:'يشغّل ' + (args.path || 'الملف')};
    if (tool === 'install_package' || tool === 'uninstall_package') return {kind:'installing', title:'يعدّل المكتبات'};
    if (tool === 'import_skill' || tool === 'read_skill' || tool === 'list_skills') return {kind:'importing_skill', title:tool === 'import_skill' ? 'يستورد مهارة' : 'يقرأ المهارات'};
    if (tool === 'detect_dependencies') return {kind:'dependencies', title:'يفحص المكتبات الناقصة'};
    return {kind:'tool', title:TOOL_LABELS[tool] || tool || 'ينفذ عملية'};
  }
  function upsertActivity(chat, patch) {
    if (!chat) return null;
    if (!Array.isArray(chat.activities)) chat.activities = [];
    const value = Object.assign({}, patch || {});
    const id = value.id || ('activity-' + Date.now().toString(36) + '-' + Math.random().toString(36).slice(2, 7));
    const index = chat.activities.findIndex(item => item.id === id);
    const previous = index >= 0 ? chat.activities[index] : {};
    const item = Object.assign({}, previous, value, {id, updatedAt:Date.now()});
    item.title = String(item.title || 'نشاط AI').slice(0, 180);
    item.detail = String(item.detail || '').slice(0, 500);
    if (index >= 0) chat.activities[index] = item; else chat.activities.push(item);
    chat.activities = chat.activities.slice(-30);
    chat.updatedAt = Date.now();
    persistChats(); renderActivities();
    return item;
  }
  function renderActivities() {
    const feed = state.els.activityFeed;
    if (!feed) return;
    const chat = ensureChat();
    const items = (chat.activities || []).slice(-12);
    feed.hidden = !items.length;
    feed.innerHTML = '';
    const labels = {thinking:'يفكر', writing:'يكتب', creating:'ينشئ', reading:'يقرأ', linting:'يفحص',
      running:'يشغّل', installing:'يثبّت', importing_skill:'يستورد', dependencies:'يفحص', tool:'يعمل'};
    const statusLabels = {running:'جارٍ', done:'تم', error:'فشل', cancelled:'ملغي'};
    items.forEach(item => {
      const card = document.createElement('div');
      card.className = 'ai-activity-card status-' + (item.status || 'running');
      card.setAttribute('data-activity-id', item.id);
      card.setAttribute('data-activity-kind', item.kind || 'tool');
      const icon = document.createElement('span'); icon.className = 'ai-activity-icon';
      if (item.status === 'running') icon.className += ' ai-spinner';
      else icon.textContent = item.status === 'error' ? '!' : item.status === 'cancelled' ? '×' : '✓';
      const body = document.createElement('div'); body.className = 'ai-activity-body';
      const title = document.createElement('b'); title.textContent = item.title || 'نشاط AI';
      const detail = document.createElement('small'); detail.textContent = item.detail || labels[item.kind] || '';
      body.appendChild(title); body.appendChild(detail);
      const stateLabel = document.createElement('span'); stateLabel.className = 'ai-activity-state';
      stateLabel.textContent = statusLabels[item.status] || item.status || '';
      card.appendChild(icon); card.appendChild(body); card.appendChild(stateLabel);
      const actions = document.createElement('div'); actions.className = 'ai-activity-actions';
      if (item.path) actions.appendChild(actionButton('افتح الكود', 'primary', () => openArtifact(item.path, null, {workspace:item.workspace || chat.workspace})));
      (item.packages || []).slice(0, 3).forEach(packageName => actions.appendChild(actionButton('تثبيت ' + packageName, 'install', () => installPackageFromAI(packageName, item.workspace || chat.workspace))));
      if (actions.children.length) card.appendChild(actions);
      feed.appendChild(card);
    });
  }
  function renderAll() { renderHistory(); renderMessages(); renderActivities(); renderSkills(); syncConfigFields(); }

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
      } else if (request.tool === 'import_skill' && args) {
        state.els.approvalCode.hidden = false;
        const skill = {
          id: args.id || undefined,
          name: args.name || 'مهارة',
          description: args.description || '',
          instructions: args.instructions || '',
          content: args.content || '',
          enabled: args.enabled !== false
        };
        state.els.approvalCode.textContent = JSON.stringify(skill, null, 2);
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
  async function executeAITool(call, workspace) {
    const info = callInfo(call, 0);
    if (!info.name) return {ok:false, error:'اسم الأداة غير موجود'};
    if (!info.arguments || typeof info.arguments !== 'object' || Array.isArray(info.arguments)) return {ok:false, error:'معاملات الأداة ليست JSON object صالحًا'};
    let initial;
    try { initial = await aiRequest('/api/ai/tool', {workspace:workspace || currentWorkspace(), tool:info.name, args:info.arguments}); }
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
    const chat = state.current;
    if (chat && Array.isArray(chat.activities)) {
      let changed = false;
      chat.activities.forEach(item => {
        if (item.status === 'running') { item.status = 'cancelled'; item.detail = 'ألغى المستخدم النشاط'; changed = true; }
      });
      if (changed) { chat.updatedAt = Date.now(); persistChats(); renderActivities(); }
    }
    if (state.pendingApproval) settlePending(false);
    setStatus('جاهز', false);
  }
  async function agentLoop(chat, run) {
    const workspace = chat.workspace || currentWorkspace();
    const thinking = upsertActivity(chat, {kind:'thinking', title:'يفكر في طلبك…', detail:'بانتظار مزود AI', status:'running', workspace});
    for (let step = 0; step < 10; step += 1) {
      if (run !== state.run) return;
      setStatus(step ? 'يفكر في نتائج الأدوات…' : 'يفكر…', true);
      upsertActivity(chat, {id:thinking.id, kind:'thinking', title:step ? 'يفكر في نتائج الأدوات…' : 'يفكر في طلبك…',
        detail:'بانتظار مزود AI', status:'running', workspace});
      const settings = state.settings;
      const data = await aiRequest('/api/ai/chat', {
        provider:settings.provider, model:settings.model, apiKey:(settings.apiKeys && settings.apiKeys[settings.provider]) || '',
        messages:chat.messages, workspace
      });
      if (run !== state.run) return;
      if (!data.ok || !data.message) throw new Error(data.error || 'لم يستجب مزود AI');
      const assistant = normalizeAssistant(data.message);
      chat.messages.push(assistant); chat.updatedAt = Date.now(); persistChats(); renderMessages();
      const calls = assistant.tool_calls || [];
      if (!calls.length) {
        upsertActivity(chat, {id:thinking.id, status:'done', detail:'اكتمل الرد', workspace});
        return;
      }
      upsertActivity(chat, {id:thinking.id, status:'done', detail:'تم استلام طلب أداة', workspace});
      for (let i = 0; i < calls.length; i += 1) {
        if (run !== state.run) return;
        const info = callInfo(calls[i], i);
        const args = info.arguments && typeof info.arguments === 'object' ? info.arguments : {};
        const activityKind = activityForTool(info.name, args);
        setStatus('ينفذ ' + (TOOL_LABELS[info.name] || info.name) + '…', true);
        const activity = upsertActivity(chat, Object.assign({status:'running', detail:'جارٍ التنفيذ', workspace}, activityKind));
        const result = await executeAITool(calls[i], workspace);
        if (run !== state.run) return;
        const resultObject = result && typeof result === 'object' ? result : {};
        const resultActivity = Object.assign({id:activity.id, status:resultObject.ok === false || resultObject.cancelled ? 'error' : 'done',
          detail:resultObject.cancelled ? 'ألغى المستخدم العملية' : resultObject.ok === false ? (resultObject.error || 'فشل العملية') : 'اكتمل',
          workspace}, activityKind);
        if (args.path) resultActivity.path = args.path;
        if (args.packages) resultActivity.packages = args.packages.slice ? args.packages.slice(0, 3) : [];
        if (Array.isArray(resultObject.missing) && resultObject.missing.length) {
          resultActivity.packages = resultObject.missing.map(item => item.package || item.module).filter(Boolean).slice(0, 3);
        }
        if (resultObject.path) resultActivity.path = resultObject.path;
        if (info.name === 'run_file' && resultObject.path) {
          resultActivity.path = resultObject.path;
          resultActivity.detail = String(resultObject.output || '').slice(-250) || 'اكتمل التشغيل';
        }
        upsertActivity(chat, resultActivity);
        chat.messages.push({role:'tool', tool_call_id:info.id, name:info.name,
          content:typeof result === 'string' ? result : JSON.stringify(result)});
        chat.updatedAt = Date.now(); persistChats(); renderAll();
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
    chat.workspace = currentWorkspace();
    chat.messages.push({role:'user', content}); chat.updatedAt = Date.now();
    if (chat.title === 'محادثة جديدة') chat.title = content.length > 46 ? content.slice(0, 46) + '…' : content;
    input.value = ''; persistChats(); renderAll(); setStatus('يفكر…', true);
    try { await agentLoop(chat, run); }
    catch (error) {
      if (run === state.run) {
        chat.messages.push({role:'error', content:String(error.message || error)});
        (chat.activities || []).forEach(item => {
          if (item.status === 'running') { item.status = 'error'; item.detail = String(error.message || error).slice(0, 500); }
        });
        chat.updatedAt = Date.now(); persistChats(); renderAll();
      }
    } finally {
      if (run === state.run) { state.busy = false; setStatus('جاهز', false); renderActivities(); }
    }
  }

  async function loadSkills() {
    const workspace = currentWorkspace();
    try {
      const response = await fetch('/api/skills?workspace=' + encodeURIComponent(workspace));
      const data = await response.json();
      if (!response.ok || !data.ok) throw new Error(data.error || 'تعذّر تحميل المهارات');
      if (currentWorkspace() !== workspace) return;
      state.skills = Array.isArray(data.skills) ? data.skills : [];
      state.skillsLoaded = true;
    } catch (_) {
      if (currentWorkspace() === workspace) { state.skills = []; state.skillsLoaded = false; }
    }
    if (currentWorkspace() === workspace) renderSkills();
  }
  async function saveSkill(skill) {
    const workspace = currentWorkspace();
    const data = await (async () => {
      const response = await fetch('/api/skills', {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify({workspace, skill})});
      const parsed = await response.json();
      if (!response.ok || !parsed.ok) throw new Error(parsed.error || 'تعذّر حفظ المهارة');
      return parsed;
    })();
    const saved = data.skill || skill;
    if (currentWorkspace() === workspace) {
      const index = state.skills.findIndex(item => (saved.id && item.id === saved.id) || (!saved.id && item.name === saved.name));
      if (index >= 0) state.skills[index] = saved; else state.skills.push(saved);
      state.skillsLoaded = true; renderSkills();
    }
    toast('ok', 'حُفظت المهارة', saved.name || skill.name);
    return data.skill || skill;
  }
  function toggleSkills(force) {
    if (!state.els.skills) return;
    state.skillsOpen = typeof force === 'boolean' ? force : !state.skillsOpen;
    state.els.skills.hidden = !state.skillsOpen;
    if (state.els.skillsBtn) state.els.skillsBtn.setAttribute('aria-expanded', String(state.skillsOpen));
    if (state.skillsOpen) { state.els.config.hidden = true; renderSkills(); }
  }
  function renderSkills() {
    const panel = state.els.skills;
    if (!panel) return;
    const list = panel.querySelector('#skillList');
    const editorBox = panel.querySelector('#skillEditor');
    list.innerHTML = '';
    if (!state.skills.length) {
      const empty = document.createElement('p'); empty.className = 'empty';
      empty.textContent = state.skillsLoaded ? 'لا توجد مهارات بعد.' : 'تعذّر تحميل المهارات.';
      list.appendChild(empty);
    }
    state.skills.forEach(skill => {
      const row = document.createElement('div'); row.className = 'skill-row';
      const info = document.createElement('button'); info.type = 'button'; info.className = 'skill-info';
      const title = document.createElement('b'); title.textContent = skill.name;
      const desc = document.createElement('small'); desc.textContent = String(skill.description || '').slice(0, 140);
      info.appendChild(title); info.appendChild(desc);
      info.onclick = () => { state.editingSkillId = skill.id;
        editorBox.querySelector('#skillName').value = skill.name || '';
        editorBox.querySelector('#skillDescription').value = skill.description || '';
        editorBox.querySelector('#skillInstructions').value = skill.instructions || '';
        editorBox.querySelector('#skillContent').value = skill.content || ''; };
      const remove = document.createElement('button'); remove.type = 'button'; remove.className = 'btn icon ghost'; remove.textContent = '×';
      remove.title = 'حذف المهارة'; remove.setAttribute('aria-label', 'حذف ' + skill.name);
      remove.onclick = async () => {
        if (!window.confirm('حذف المهارة ' + skill.name + '؟')) return;
        try {
          const response = await fetch('/api/skills?id=' + encodeURIComponent(skill.id || '') + '&workspace=' + encodeURIComponent(currentWorkspace()), {method:'DELETE'});
          const data = await response.json(); if (!response.ok || !data.ok) throw new Error(data.error || 'فشل الحذف');
          state.skills = state.skills.filter(item => item.id !== skill.id && item.name !== skill.name); renderSkills(); toast('ok', 'حُذفت المهارة', skill.name);
        } catch (error) { toast('err', 'تعذّر الحذف', String(error)); }
      };
      row.appendChild(info); row.appendChild(remove); list.appendChild(row);
    });
    if (editorBox) {
      const context = editorBox.querySelector('#skillContext');
      context.textContent = 'تُضاف هذه المهارة إلى تعليمات AI عند طلب المهارات ذات الصلة. راجع العملية قبل استيراد مهارة من AI.';
      if (state.editingSkillId) {
        context.textContent += ' التعديل يحافظ على معرّف المهارة.';
        editorBox.querySelector('#skillName').focus();
      } else state.editingSkillId = null;
    }
  }

  function createOverlay() {
    const chat = document.createElement('div'); chat.className = 'ai-chat'; chat.id = 'aiChat'; chat.hidden = true; chat.setAttribute('role', 'dialog'); chat.setAttribute('aria-label', 'محادثة PyMo AI');
    chat.innerHTML =
      '<header class="ai-header"><div class="ai-header-left">' +
        '<button type="button" class="btn icon ghost" id="aiBack" title="العودة إلى IDE" aria-label="العودة إلى IDE">' + BackSVG + '</button>' +
        '<button type="button" class="btn icon ghost" id="aiHistoryBtn" title="سجل المحادثات" aria-label="سجل المحادثات">' + HistorySVG + '</button>' +
        '<button type="button" class="btn icon ghost" id="aiSkillsBtn" title="المهارات" aria-label="المهارات" aria-expanded="false">' + SkillSVG + '</button>' +
      '</div><div class="ai-title"><strong>PyMo AI</strong><small id="aiProviderLabel">إعداد المزود</small></div>' +
      '<div class="ai-header-right"><button type="button" class="btn icon ghost" id="aiNewChat" title="محادثة جديدة" aria-label="محادثة جديدة">' + PlusSVG + '</button><button type="button" class="btn icon ghost" id="aiConfigBtn" title="إعدادات AI" aria-label="إعدادات AI">' + SettingsSVG + '</button></div></header>' +
      '<div class="ai-chat-body"><div class="ai-history-backdrop" id="aiHistoryBackdrop" hidden></div><aside class="ai-history" id="aiHistory" aria-label="سجل المحادثات"><div class="ai-history-head"><strong>المحادثات</strong><button type="button" class="btn icon ghost" id="aiHistoryNew" title="محادثة جديدة">' + PlusSVG + '</button></div><div class="ai-history-list" id="aiHistoryList"></div></aside>' +
      '<section class="ai-config-panel" id="aiConfigPanel" hidden><div data-ai-config id="aiConfigBody"></div></section>' +
      '<section class="ai-skills-panel" id="aiSkillsPanel" hidden aria-label="إدارة المهارات"><div class="ai-panel-head"><strong>المهارات</strong><span>تعليمات قابلة للحفظ والاستيراد</span></div>' +
      '<div class="ai-skills-layout"><div id="skillList" class="skill-list"></div><div id="skillEditor" class="skill-editor">' +
      '<h3>إنشاء / تعديل مهارة</h3><label>الاسم<input id="skillName" maxlength="80" placeholder="mypy"></label>' +
      '<label>الوصف<input id="skillDescription" maxlength="500" placeholder="متى استخدم هذه المهارة"></label>' +
      '<label>التعليمات<textarea id="skillInstructions" rows="4" placeholder="خطوات واضحة لأداء المهمة"></textarea></label>' +
      '<label>مرجع إضافي اختياري (نص، لا يُنفّذ)<textarea id="skillContent" rows="3" placeholder="أمثلة، روابط أو تعليمات مرجعية"></textarea></label>' +
      '<p id="skillContext" class="hint"></p><div class="skill-editor-actions"><button type="button" class="btn" id="skillNew">جديد</button><button type="button" class="btn btn-run" id="skillSave">حفظ المهارة</button></div></div></div></section>' +
      '<div id="aiActivityFeed" class="ai-activity-feed" hidden aria-label="نشاط AI"></div><div class="ai-messages" id="aiMessages" aria-live="polite"></div><div class="ai-status" id="aiStatus">جاهز</div></div>' +
      '<form class="ai-composer" id="aiComposer"><textarea id="aiInput" rows="1" placeholder="اسأل PyMo AI عن مشروعك…" aria-label="رسالة إلى AI"></textarea><button type="button" class="btn icon ghost" id="aiStop" title="إيقاف" aria-label="إيقاف">■</button><button type="submit" class="btn btn-run" id="aiSend" title="إرسال" aria-label="إرسال">' + SendSVG + '</button></form>';
    document.body.appendChild(chat);
    const approval = document.createElement('div'); approval.className = 'ai-approval'; approval.id = 'aiApproval'; approval.hidden = true;
    approval.innerHTML = '<div class="ai-approval-card" role="alertdialog" aria-modal="true" aria-labelledby="aiApprovalTitle"><h3 id="aiApprovalTitle">تأكيد العملية الحساسة</h3><p class="ai-approval-operation" id="aiApprovalOperation"></p><p class="ai-approval-warning" id="aiApprovalWarning"></p><pre id="aiApprovalCode" hidden></pre><div class="ai-approval-actions"><button type="button" class="btn" id="aiApprovalCancel">إلغاء</button><button type="button" class="btn btn-run danger" id="aiApprovalConfirm">نعم، نفّذ العملية</button></div></div>';
    document.body.appendChild(approval);
    state.els = {chat, history:qs('#aiHistory', chat), historyBackdrop:qs('#aiHistoryBackdrop', chat), historyList:qs('#aiHistoryList', chat),
      config:qs('#aiConfigPanel', chat), skills:qs('#aiSkillsPanel', chat), skillsBtn:qs('#aiSkillsBtn', chat), activityFeed:qs('#aiActivityFeed', chat),
      messages:qs('#aiMessages', chat), status:qs('#aiStatus', chat), input:qs('#aiInput', chat),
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
    qs('#aiSkillsBtn', state.els.chat).addEventListener('click', () => toggleSkills());
    qs('#skillNew', state.els.chat).addEventListener('click', () => { state.editingSkillId = null; ['skillName','skillDescription','skillInstructions','skillContent'].forEach(id => { qs('#' + id, state.els.chat).value = ''; }); });
    qs('#skillSave', state.els.chat).addEventListener('click', async () => {
      const skill = {name:qs('#skillName', state.els.chat).value.trim(), description:qs('#skillDescription', state.els.chat).value.trim(),
        instructions:qs('#skillInstructions', state.els.chat).value.trim(), content:qs('#skillContent', state.els.chat).value.trim()};
      if (state.editingSkillId) skill.id = state.editingSkillId;
      if (!skill.name) return toast('warn', 'الاسم مطلوب', 'اكتب اسمًا للمهارة.');
      if (!skill.instructions) return toast('warn', 'التعليمات مطلوبة', 'اكتب تعليمات واضحة للمهارة.');
      try {
        await saveSkill(skill);
        state.editingSkillId = null;
      } catch (error) { toast('err', 'تعذّر حفظ المهارة', String(error)); }
    });
    qs('#aiComposer', state.els.chat).addEventListener('submit', event => { event.preventDefault(); sendAIMessage(); });
    qs('#aiStop', state.els.chat).addEventListener('click', cancelAgent);
    state.els.input.addEventListener('keydown', event => { if (event.key === 'Enter' && !event.shiftKey && !event.isComposing) { event.preventDefault(); sendAIMessage(); } });
    const previousBack = window.__pyraHandleNativeBack;
    window.__pyraHandleNativeBack = function () {
      if (!state.els.approval.hidden) { settlePending(false); return true; }
      if (!state.els.chat.hidden) { closeChat(); return true; }
      return previousBack ? previousBack() : false;
    };
    renderAll(); setStatus('جاهز', false); loadProviders(); loadSkills();
    window.PyraAI = {openChat, closeChat, newChat, openConfig, sendMessage:sendAIMessage, openArtifact, fetchModels, loadSkills};
  }
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', init);
  else init();
})();
