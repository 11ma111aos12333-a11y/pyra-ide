/* ═════ متوافق أندرويد المدمج: يحوّل SSE إلى polling فائق السرعة ويعبئ رمز الحماية ═════ */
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
  window.fetch = async function(input, init){
    init = init || {};
    if (typeof input === 'string' && input.startsWith('/api/')){
      init.headers = Object.assign({}, init.headers || {}, { 'X-Pyra-Token': await getToken() });
    }
    return origFetch(input, init);
  };
  class PollSource {
    constructor(url){
      this.url = url;
      this.closed = false;
      this.listeners = {};
      this.pos = 0;
      this.uiseq = -1;
      this._lastUiType = null;
      this._lastUiObj = null;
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
        const t0 = performance.now();
        let budgetMs = (this._lastUiType === 'pygame' || this._lastUiType === 'turtle') ? 16 : 90;
        try{
          const r = await window.fetch(`/api/run/${rid}/poll?pos=${this.pos}&uiseq=${this.uiseq}`);
          const d = await r.json();
          if (d && d.ok){
            this.pos = d.pos;
            for (const ln of (d.lines || [])){
              if (ln.k === 'out') this._fire('out', {s: ln.s});
              else if (ln.k === 'err') this._fire('err', {s: ln.s});
              else if (ln.k === 'input') this._fire('input', {});
              else if (ln.k === 'echo') this._fire('out', {s: ln.s});
              else if (ln.k === 'ui' && ln.s){
                this._lastUiObj = ln.s;
                this._lastUiType = ln.s.type || this._lastUiType;
                this._fire('ui', ln.s);
              }
            }
            const curType = d.ui_type || (d.ui && d.ui.type) || this._lastUiType;
            if (curType) this._lastUiType = curType;
            if (d.ui && d.ui.type){
              this._lastUiObj = d.ui;
              if (d.ui_seq !== this.uiseq){
                this.uiseq = d.ui_seq;
                this._fire('ui', d.ui);
              }
            } else if (typeof d.ui_seq === 'number'){
              this.uiseq = d.ui_seq;
            }
            if (d.finished){
              const uiFinal = d.ui || this._lastUiObj || {};
              this._fire('eof', {
                status: d.status,
                mode: 'embedded',
                turtle: uiFinal.type === 'turtle' ? uiFinal : null,
                tk: uiFinal.type === 'tk' ? uiFinal : null,
                pygame: uiFinal.type === 'pygame' ? uiFinal : null
              });
              this._fire('end', {});
              return;
            }
            budgetMs = (this._lastUiType === 'pygame' || this._lastUiType === 'turtle') ? 16 : 34;
          }
        }catch(e){}
        const elapsed = performance.now() - t0;
        setTimeout(tick, Math.max(2, Math.round(budgetMs - elapsed)));
      };
      tick();
    }
    close(){ this.closed = true; }
  }
  window.EventSource = PollSource;
})();
