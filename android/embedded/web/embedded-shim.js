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
  window.fetch = function(input, init){
    init = init || {};
    if (typeof input === 'string' && input.startsWith('/api/')){
      if (TOKEN){
        init.headers = Object.assign({}, init.headers || {}, { 'X-Pyra-Token': TOKEN });
        return origFetch(input, init);
      }
      return getToken().then(tok => {
        init.headers = Object.assign({}, init.headers || {}, { 'X-Pyra-Token': tok });
        return origFetch(input, init);
      });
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
      this._timer = 0;
      this._raf = 0;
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
    _scheduleNext(isAnim, delayMs){
      if (this.closed) return;
      if (isAnim && typeof requestAnimationFrame === 'function'){
        this._raf = requestAnimationFrame(() => {
          this._raf = 0;
          this._tick();
        });
      } else {
        this._timer = setTimeout(() => {
          this._timer = 0;
          this._tick();
        }, Math.max(4, delayMs));
      }
    }
    _start(){
      const m = this.url.match(/\/api\/run\/([^/]+)\/stream/);
      if(!m){ return; }
      this._rid = m[1];
      this._tick();
    }
    async _tick(){
      if (this.closed) return;
      const t0 = performance.now();
      let isAnim = (this._lastUiType === 'pygame' || this._lastUiType === 'turtle');
      let budgetMs = isAnim ? 16 : 36;
      try{
        const r = await window.fetch(`/api/run/${this._rid}/poll?pos=${this.pos}&uiseq=${this.uiseq}`);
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
          if (Array.isArray(d.ui_frames)){
            // فروقات pygame صغيرة — مرّرها واحدة واحدة (المتسلسل يتراكمها)
            if (typeof d.ui_seq === 'number') this.uiseq = d.ui_seq;
            for (const f of d.ui_frames){
              if (f && f.type){
                this._lastUiObj = f;
                this._lastUiType = f.type;
                this._fire('ui', f);
              }
            }
          } else if (d.ui && d.ui.type){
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
          isAnim = (this._lastUiType === 'pygame' || this._lastUiType === 'turtle');
          budgetMs = isAnim ? 16 : 34;
        }
      }catch(e){}
      const elapsed = performance.now() - t0;
      this._scheduleNext(isAnim, Math.round(budgetMs - elapsed));
    }
    close(){
      this.closed = true;
      if (this._timer){ clearTimeout(this._timer); this._timer = 0; }
      if (this._raf && typeof cancelAnimationFrame === 'function'){ cancelAnimationFrame(this._raf); this._raf = 0; }
    }
  }
  window.EventSource = PollSource;
})();
