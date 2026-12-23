(() => {
  const panel = document.getElementById('ev');
  const form = panel.querySelector('form'), status = panel.querySelector('p');
  const map = panel.querySelector('.ev-map'), list = panel.querySelector('.ev-list');
  const project = document.getElementById('project-filter');
  let module = '', platform = '', seq = 0, timer;
  const diagram = document.createElement('div');
  panel.insertBefore(diagram, map);
  function draw(graph, query) {
    // Only connect a filtered result set to its own aggregates. Two categories
    // connected through that set need not co-occur in any particular thread.
    diagram.replaceChildren();
    const groups = [graph.platforms,graph.modules].map(values =>
      Object.entries(values).sort((a,b) => b[1]-a[1]).slice(0,6));
    if (!graph.nodes.length || panel.clientWidth < 620) return;
    const svg = document.createElementNS('http://www.w3.org/2000/svg','svg');
    svg.setAttribute('viewBox','0 0 840 244');
    svg.setAttribute('role','group');
    svg.setAttribute('aria-label','Top sources and modules connected through matching conversations');
    function part(tag, attrs) {
      const child=document.createElementNS(svg.namespaceURI,tag);
      Object.entries(attrs).forEach(([k,v])=>child.setAttribute(k,v));
      svg.append(child);
      return child;
    }
    groups.forEach((rows,side)=>rows.forEach(([key,n],i)=>{
      const y=122+(i-(rows.length-1)/2)*38, x=side?553:287;
      part('path',{d:`M420 122 C${x} 122 420 ${y} ${x} ${y}`,stroke:'#40bd8b',
        'stroke-opacity':0.52,'stroke-width':1+4*Math.sqrt(n/rows[0][1]),fill:'none'});
      part('circle',{cx:x,cy:y,r:4,fill:'#40bd8b'});
      const text=part('text',{x:x+(side?12:-12),y:y+5,fill:'currentColor','font-size':14,
        'text-anchor':side?'start':'end',tabindex:0,role:'button',style:'cursor:pointer'});
      text.textContent=key.slice(0,30).replaceAll('-',' ')+' · '+n;
      text.onclick=()=>{if(side) module=key;else platform=key;load();};
      text.onkeydown=e=>{if(e.key==='Enter'||e.key===' '){e.preventDefault();text.onclick();}};
    }));
    part('rect',{x:334,y:100,width:172,height:44,rx:18,fill:'#12563f'});
    part('text',{x:420,y:127,fill:'white','font-size':14,'text-anchor':'middle'}).textContent=
      (query||module||platform||'All conversations').slice(0,19);
    diagram.append(svg);
  }
  function add(parent, tag, text) {
    const el = document.createElement(tag);
    el.textContent = text;
    parent.append(el);
    return el;
  }
  function button(parent, label, click) {
    const b = add(parent, 'button', label);
    b.type = 'button';
    b.className = 'btn btn-ghost btn-sm';
    b.onclick = click;
    return b;
  }
  function column(title, values, selected, change) {
    const col = add(map, 'div', '');
    add(col, 'strong', title);
    button(col, 'All', () => change('')).setAttribute('aria-pressed', !selected);
    for (const [name, count] of Object.entries(values).sort((a,b) => b[1]-a[1])) {
      const b = button(col, name.replaceAll('-', ' ') + ' · ' + count, () => change(name));
      b.setAttribute('aria-pressed', selected === name);
      b.style.setProperty('--share', 100 * count / Math.max(...Object.values(values)) + '%');
    }
    if (selected && !values[selected]) button(col, selected + ' ×', () => change(''));
  }
  function show(row) {
    const card = add(list, 'article', '');
    add(card, 'small', [row.app, row.role, row.recorded?.slice(0,10), row.branch].filter(Boolean).join(' · '));
    button(card, row.title || 'Untitled', () => {
      switchDashTab('map');
      openArchiveConversation(row.cid, row.kind === 'attachment' ? null : row.mid, undefined, undefined, 'Source passage');
    });
    if (row.snippet) add(card, 'p', row.snippet);
    if (row.labels) add(card, 'small', row.labels.replaceAll(',', ' · ').replaceAll('-', ' '));
  }
  async function load(offset=0) {
    clearTimeout(timer);
    const current = ++seq;
    diagram.replaceChildren();
    map.replaceChildren();
    list.replaceChildren();
    status.textContent = 'Looking up connections…';
    const body = {project:project.value,query:form.elements[0].value,role:form.elements[1].value,
      semantic:form.querySelector('[type=checkbox]').checked,module,platform,offset};
    try {
      const response = await productFetch('/archive/knowledge/explore', {
        method:'POST', headers:{'Content-Type':'application/json'},body:JSON.stringify(body)
      });
      const data = await response.json();
      if (current !== seq || project.value !== body.project) return;
      if (!response.ok) throw Error(data.detail || 'Could not open the index.');
      if (!data.ready) {
        const progress = data.progress || {};
        status.textContent = progress.state === 'retrying' ? 'Indexing delayed. Retrying automatically.' :
          progress.total ? 'Organizing changes · ' + progress.done + ' of ' + progress.total :
          'No current index yet. New imports are organized in the background.';
        timer = setTimeout(() => { if (panel.offsetWidth) load(); }, 10000);
        return;
      }
      const unassigned = data.modules.unassigned || 0;
      status.textContent = data.searchable + ' indexed conversations · ' +
        (data.searchable - unassigned) + ' with suggested modules · ' +
        unassigned + ' unassigned · ' + data.empty +
        ' without searchable text · Local phrase matches can overlap. Shared topics suggest a connection. Verify it in the original.' +
        (data.vector_state === 'waiting' ? ' Related passages are still being indexed.' :
          body.semantic && !data.semantic ? ' Local semantic search is unavailable.' : '');
      draw(data.graph,body.query);
      column('Modules in this project', data.modules, module, x => {module=x;platform='';load();});
      column('Matching sources', data.graph.platforms, platform, x => {platform=x;load();});
      column('Topics in matching threads', data.graph.modules, module, x => {module=x;load();});
      if (data.graph.subjects?.length) {
        add(list,'strong','Recurring subjects in these conversations');
        const topics=add(list,'div','');
        for (const item of data.graph.subjects) {
          button(topics,item.name+' · '+item.threads,()=>{
            form.elements[0].value=item.name;
            load();
          });
        }
      }
      add(list,'strong',data.graph.nodes.length ? 'Matching conversations' : 'No matching conversations');
      data.graph.nodes.forEach(show);
      if (offset) button(list,'Previous',()=>load(offset-15));
      if (data.more) button(list,'Next',()=>load(offset+15));
      if (data.suggestions.length) {
        add(list,'h3','Similar passages · suggestions');
        data.suggestions.forEach(show);
      }
    } catch (error) {
      if (current === seq) status.textContent = error.message;
    }
  }
  form.onsubmit = event => {event.preventDefault();load();};
  project.addEventListener('change', () => {
    seq++; module=platform=''; diagram.replaceChildren(); map.replaceChildren(); list.replaceChildren();
    if (panel.offsetWidth) load();
  });
  window.loadEvidence = load;
  if (panel.offsetWidth) load();
})();
