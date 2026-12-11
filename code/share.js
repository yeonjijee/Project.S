/* Project.S — 공유 아카이브
   링크를 주고받은 사람끼리 같은 '그룹(room)'이 되고, 그 그룹의 기록이 아카이브 지구본에 함께 뜬다.
   · 링크에 ?room=그룹아이디 가 붙어 들어오면 그 그룹에 들어간다(이 브라우저에 기억).
   · 그 뒤 테스트를 하면 결과가 그룹에도 올라간다(/api/archive).
   · 온라인 저장소가 아직 연결 안 됐으면, 링크 안에 기록을 직접 담아 보내서 받은 사람도 그 기록은 볼 수 있다. */
(function(){
  const KEY = 'projectR_archive', ROOM_KEY = 'ps_room', UP_KEY = 'ps_uploaded';
  const API = '/api/archive';
  const ls = {
    get(k){ try{ return localStorage.getItem(k); }catch(e){ return null; } },
    set(k, v){ try{ localStorage.setItem(k, v); }catch(e){} }
  };
  function localRecords(){ try{ return JSON.parse(ls.get(KEY) || '[]'); }catch(e){ return []; } }
  function recId(r){ return r.id || ('t' + (r.ts || 0).toString(36) + (r.nickname || '').length); }
  function newId(n){ const a = 'abcdefghijkmnpqrstuvwxyz23456789'; let s = ''; const b = new Uint8Array(n); crypto.getRandomValues(b); b.forEach(x => s += a[x % a.length]); return s; }

  // 주소의 ?room= 을 기억해 둔다
  const q = new URLSearchParams(location.search);
  const qRoom = (q.get('room') || '').toLowerCase();
  if(/^[a-z0-9]{6,16}$/.test(qRoom)) ls.set(ROOM_KEY, qRoom);

  // 링크 안에 담겨 온 기록(?r=) — 저장소가 없을 때의 대안
  let linked = null;
  try{
    const r = q.get('r');
    if(r){ const json = decodeURIComponent(escape(atob(r.replace(/-/g, '+').replace(/_/g, '/')))); linked = JSON.parse(json); linked.id = linked.id || recId(linked); }
  }catch(e){ linked = null; }

  let roomRecords = [];        // 서버에서 받아온 그룹 기록
  let storageOk = null;        // null = 아직 모름, true/false

  function room(){ const r = ls.get(ROOM_KEY); return /^[a-z0-9]{6,16}$/.test(r || '') ? r : null; }
  function ensureRoom(){ let r = room(); if(!r){ r = newId(6); ls.set(ROOM_KEY, r); } return r; }

  function allRecords(){
    const seen = new Set(), out = [];
    [...localRecords(), ...roomRecords, ...(linked ? [linked] : [])].forEach(r => {
      if(!r || !r.heroName) return;
      const id = recId(r);
      if(seen.has(id)) return;
      seen.add(id); out.push(r);
    });
    return out;
  }

  async function fetchRoom(){
    const r = room();
    if(!r) return [];
    try{
      const res = await fetch(API + '?room=' + r, { cache:'no-store' });
      if(!res.ok){ storageOk = false; return []; }
      const data = await res.json();
      storageOk = true;
      roomRecords = Array.isArray(data.records) ? data.records : [];
      return roomRecords;
    }catch(e){ storageOk = false; return []; }
  }

  function uploadedSet(){ try{ return new Set(JSON.parse(ls.get(UP_KEY) || '[]')); }catch(e){ return new Set(); } }
  async function upload(rec, r){
    r = r || room();
    if(!r || !rec) return false;
    const id = recId(rec);
    const done = uploadedSet();
    if(done.has(r + ':' + id)) return true;
    try{
      const res = await fetch(API, { method:'POST', headers:{ 'Content-Type':'application/json' }, body: JSON.stringify({ room:r, record:{ ...rec, id } }) });
      storageOk = res.ok;
      if(res.ok){ done.add(r + ':' + id); ls.set(UP_KEY, JSON.stringify([...done].slice(-500))); }
      return res.ok;
    }catch(e){ storageOk = false; return false; }
  }
  // 이 브라우저에서 한 기록을 전부 그룹에 올린다(이미 올린 건 건너뜀)
  async function uploadMine(r){
    let ok = true;
    for(const rec of localRecords()){ if(!(await upload(rec, r))) { ok = false; break; } }
    return ok;
  }

  function encodeRec(rec){
    const keep = ['id','ts','nickname','heroName','heroSeries','heroColor','similarity','freeText','aiOneLiner','aiExplanation','matchedKeywords'];
    const o = {}; keep.forEach(k => { if(rec[k] != null && rec[k] !== '') o[k] = rec[k]; });
    o.id = recId(rec);
    return btoa(unescape(encodeURIComponent(JSON.stringify(o)))).replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/, '');
  }

  function toast(msg){
    let t = document.getElementById('psToast');
    if(!t){ t = document.createElement('div'); t.id = 'psToast'; t.className = 'ps-toast'; document.body.appendChild(t); }
    t.textContent = msg; t.classList.add('on');
    clearTimeout(t._h); t._h = setTimeout(() => t.classList.remove('on'), 2600);
  }

  // 공유하기 — rec가 있으면 그 기록이 열린 채로 보이는 링크
  async function share(rec){
    const r = ensureRoom();
    const ok = await uploadMine(r);
    if(rec) await upload(rec, r);
    // 짧은 링크 — 사이트주소/a/그룹아이디(/내기록 끝 6자리). 서버(vercel.json)가 아카이브 화면으로 보내준다
    let url = location.origin + '/a/' + r + (rec ? '/' + recId(rec).slice(-6) : '');
    if(!ok && rec){   // 저장소가 아직 없으면 기록을 링크에 담아 보낸다(이때만 길어짐)
      url = location.origin + '/code/archive/index.html?room=' + r + '&open=' + recId(rec).slice(-6) + '&r=' + encodeRec(rec);
    }
    const text = (rec ? `나의 수호 영웅은 ${rec.heroName}!\n` : '') + '당신에게 딱 맞는 수호 영웅을 매칭해 드립니다!\n성격 기반 캐릭터 매칭과 AI 한 줄 분석이 들어있는 슈퍼전대 시리즈 캐릭터 데이터 프로젝트';
    try{
      if(navigator.share && matchMedia('(pointer: coarse)').matches){ await navigator.share({ title:'Project.S — 멸종된 영웅들', text, url }); return url; }
    }catch(e){ if(e && e.name === 'AbortError') return url; }
    try{ await navigator.clipboard.writeText(text + '\n' + url); toast('링크를 복사했어요 — 친구에게 붙여 넣어 보내주세요'); }
    catch(e){ prompt('이 링크를 복사해서 보내주세요', url); }
    return url;
  }

  window.PS = { room, ensureRoom, allRecords, fetchRoom, upload, uploadMine, share, toast, recId, linked: () => linked, storageOk: () => storageOk, openId: q.get('open') };
})();
