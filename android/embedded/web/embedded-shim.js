/* ═════ متوافق أندرويد المدمج: يحوّل SSE إلى polling ويعبئ رمز الحماية ═════ */
(function(){
  const origFetch = window.fetch;
  let TOKEN = null;
  async function getToken(){
    if (TOKEN) return TOKEN;
    try{
      const r = await origFetch('/api/pyra-token');
      const d = await r.json();
      TOKEN = d.token || '';
    }catch(e){ TOKEN = ''; }
    return TOKEN;
  }
  // كل طلب fetch: أضف رأس الرمز
  window.fetch = async function(input, init){
    init = init || {};
    if (typeof input === 'string' && input.startsWith('/api/')){
      init.headers = Object.assign({}, init.headers || {}, { 'X-Pyra-Token': await getToken() });
    }
    return origFetch(input, init);
  };
  // EventSource مزيف يعتمد polling
  class PollSource {
    constructor(url){
      this.url = url;
      this.closed = false;
      this.listeners = {};
      this.pos = 0;
      this._lastUi = null;
      this._start();
    }
    addEventListener(ev, fn){
      (this.listeners[ev] = this.listeners[ev] || []).push(fn);
    }
    _fire(ev, data){
      (this.listeners[ev] || []).forEach(fn => {
        try{ fn({ data: JSON.stringify(data) }); }catch(e){}
      });
    }
    _start(){
      const m = this.url.match(/\/api\/run\/([^/]+)\/stream/);
      if(!m){ return; }
      const rid = m[1];
      const tick = async () => {
        if (this.closed) return;
        let nextMs = 100;
        try{
          const r = await window.fetch(`/api/run/${rid}/poll?pos=${this.pos}`);
          const d = await r.json();
          if (d && d.ui && d.ui.type === 'pygame') nextMs = 34;
          if (d.ok){
            this.pos = d.pos;
            for (const ln of (d.lines || [])){
              if (ln.k === 'out') this._fire('out', {s: ln.s});
              else if (ln.k === 'err') this._fire('err', {s: ln.s});
              else if (ln.k === 'input') this._fire('input', {});
              else if (ln.k === 'echo') this._fire('out', {s: ln.s});
              else if (ln.k === 'ui'){
                this._lastUi = JSON.stringify(ln.s);
                this._fire('ui', ln.s);
              }
            }
            // لا تكرر نفس الحمولة كل دورة (كانت ui_close تتكرر وتُغلق النافذة مرارًا)
            if (d.ui && d.ui.type){
              const sig = JSON.stringify(d.ui);
              if (sig !== this._lastUi){ this._lastUi = sig; this._fire('ui', d.ui); }
            }
            if (d.finished){
              this._fire('eof', {status: d.status, mode: 'embedded', turtle: (d.ui||{}).type==='turtle' ? d.ui : null, tk: (d.ui||{}).type==='tk' ? d.ui : null, pygame: (d.ui||{}).type==='pygame' ? d.ui : null});
              this._fire('end', {});
              return;
            }
          }
        }catch(e){}
        setTimeout(tick, nextMs);
      };
      tick();
    }
    close(){ this.closed = true; }
  }
  window.EventSource = PollSource;
})();
