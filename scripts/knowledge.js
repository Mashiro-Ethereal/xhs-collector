const kb=data.knowledge||{}, courses=kb.routes||[]
const volumes=courses.flatMap(r=>r.books)
const lessons=new Map(), owners=new Map()
for(const b of volumes)for(const s of b.sections){lessons.set(s.id,s);owners.set(s.id,b)}
const completed=new Set(Object.keys(kb.links||{}))
const questionsByCode=new Map((data.bank||[]).map(q=>[q.code,q]))
const shown=new Map()
const learnURL=params=>'知识目录.html#'+new URLSearchParams(params)
const headingLink=(s,code)=>learnURL({s:s.id,from:code,back:new URLSearchParams(state).toString()})
function tableHTML(p){
 const cells=l=>l.trim().slice(1,-1).split(/(`[^`]*`)/).reduce((row,part,i)=>{
  if(i%2)row[row.length-1]+=part
  else {const [first,...rest]=part.split('|');row[row.length-1]+=first;row.push(...rest)}
  return row
 },[''])
 const lines=p.trim().split('\n'), headers=cells(lines[0])
 function row(parts,tag){
  return '<tr>'+parts.map(v=>'<'+tag+'>'+references(v.trim())+'</'+tag+'>').join('')+'</tr>'
 }
 return '<div class="tablewrap" tabindex="0"><table><thead>'+row(headers,'th')+'</thead><tbody>'+lines.slice(2).map(l=>row(cells(l),'td')).join('')+'</tbody></table></div>'
}
function relatedLessons(code,reading){
 const list=(kb.links?.[code]||[]).map(a=>lessons.get(a))
 if(!list.length)return ''
 const jump=s=>`<a href="${esc(headingLink(s,code))}">${esc(s.title)} ↗</a>`
 const paths=list.map((s,i)=>(i&&owners.get(list[i-1].id)===owners.get(s.id)?'':'<strong>'+esc(owners.get(s.id).title)+'</strong>')+`<a href="${esc(headingLink(s,code))}" class="studyjump" data-section="${s.id}">${esc(s.title)} ↗</a>`).join('')
 const body=list.map(s=>{
  const before=reading&&shown.get(s.id)
  if(reading&&!before)shown.set(s.id,code)
  const start=`<div class="lessonhead"><small>${esc(owners.get(s.id).title)}</small>${jump(s)}</div>`
  if(before)return `<details class="repeat"><summary>再读 · ${esc(s.title)}（见 ${before}）</summary>${start}<div data-copy="${s.id}"></div></details>`
  return `<section class="inlineLesson">${start}${answerText(s.body)}</section>`
 }).join('')
 return `<div class="studyjumps">${paths}</div>${body}`
}
document.addEventListener('toggle',e=>{
 if(!e.target.open||!e.target.matches('details.repeat'))return
 const el=e.target.querySelector('[data-copy]')
 if(el&&!el.childElementCount)el.innerHTML=answerText(lessons.get(el.dataset.copy).body)
},true)
function libraryReader(){
 const app=$('app')
 const href=(s,extra={})=>'#'+new URLSearchParams({...state,s,...extra})
 const anchor=(s,text,cls='')=>`<a class="${cls}" href="${esc(href(s))}">${esc(text)}</a>`
 function index(){
  const words=clean(state.q||'').trim().split(/\s+/).filter(Boolean)
  const intro=`<div class="lessonIntro between"><div><h2>按专题学习</h2><p>选择章节阅读讲解，切换到自测可查看关联面试题和原始问法。</p></div><div class="row">${ref('统一题库.html','全部题目')}${ref('统一题库.html#level=P0&read=1','P0 连读')}</div></div>`
  const quick=courses.map((c,i)=>`<a href="#route=${i}" class="pill ${String(i)===state.route?'green':''}">${esc(c.name)}</a>`).join('')
  const content=courses.map((course,i)=>{
   if(state.route!=null&&state.route!=String(i))return ''
   const blocks=course.books.map((b,j)=>{
    const matches=b.sections.filter(s=>!words.length||contains([course.name,b.title,s.title,s.body,...s.codes].join(' '),words))
    if(!matches.length)return ''
    const count=new Set(b.sections.flatMap(s=>s.codes)).size
    return `<section class="box volume" id="book-${b.id}"><small>${String(j+1).padStart(2,'0')}　/　${b.sections.length} 节 · ${count} 题</small><h3>${anchor(matches[0].id,b.title)}</h3>
    <ol>${matches.map(s=>`<li value="${b.sections.indexOf(s)+1}">${anchor(s.id,s.title)}</li>`).join('')}</ol></section>`
   }).join('')
   return blocks?`<section class="course"><h2>${esc(course.name)}</h2><p class="muted">${esc(course.intro)}</p><div class="volumes">${blocks}</div></section>`:''
  }).join('')
  return intro+`<div class="chips routes"><a class="pill" href="#">全部</a>${quick}</div>`+(content||'<p class="empty">没有匹配的章节。可在 data/study/知识 下添加 Markdown 讲解并重新构建。</p>')
 }
 function recall(s){
  return s.codes.map(c=>{
   const q=questionsByCode.get(c)
   if(!q)return ''
   const m=studyItems[c]||{}
   const detail=m.body?`<details><summary>本题细节与实现</summary><div class="prose">${answerText(m.body)}</div></details>`:''
   const personal=(m.meta?.['需本人确认']||[]).map(x=>`<p class="annotation personal">需本人确认　${esc(x)}</p>`).join('')
   return `<div class="recall"><div class="byline">${pill(gradeOf(q))}<a href="统一题库.html#${c}" class="codeid">${c} · ${esc(q.title)} ↗</a></div>
   <details><summary>${q.sources.length} 条原始问法与出处</summary>${q.sources.map(src=>`<p>${sourceLink(src.n,'questions')} ${esc([src.origin,src.team,src.round,src.source].filter(Boolean).join(' · '))}　${esc(src.text)}</p>`).join('')}</details>${detail}${personal}</div>`
  }).join('')
 }
 function article(s){
  const b=owners.get(s.id), i=volumes.indexOf(b), course=courses.find(c=>c.books.includes(b)), test=state.test==='1'
  const back=new URLSearchParams(state.back||'')
  if(state.from)back.set('focus',state.from)
  const origin=questionsByCode.has(state.from)?ref('统一题库.html#'+back,'返回 '+state.from):''
  const contents=b.sections.map((t,j)=>anchor(t.id,(j+1)+'　'+t.title,t===s?'at':'')).join('')
  const toc=`<aside class="box lessonNav"><strong>${esc(course.name)}</strong>${contents}</aside>`
  const indexState={book:b.id}
  if(state.q)indexState.q=state.q
  if(state.route!=null)indexState.route=state.route
  const controls=`<div class="readerbar between"><div class="row">${ref(learnURL(indexState),'知识目录')}${origin}</div><a class="secondary" href="${esc(href(s.id,{test:test?'0':'1'}))}">${test?'展开学习':'折叠自测'}</a></div>`
  const previous=volumes[i-1],next=volumes[i+1]
  const links=`<div class="turnpage">${previous?anchor(previous.sections[0].id,'上一篇 · '+previous.title):''}${next?anchor(next.sections[0].id,'下一篇 · '+next.title):''}</div>`
  const pages=b.sections.map((t,j)=>{
   const lesson=`<div class="prose">${answerText(t.body)}</div>`
   const related=`<div class="recallList"><h4>关联题目 · ${t.codes.length}</h4>${recall(t)}</div>`
   return `<section class="chapter" id="${t.id}"><small>${esc(b.title)}　·　第 ${j+1} 节　/　${b.sections.length}</small><h2>${anchor(t.id,t.title)}</h2>${test?related+'<details><summary>查看本节讲解</summary>'+lesson+'</details>':lesson+related}</section>`
  }).join('')
  return controls+`<div class="reading">${toc}<article class="box studycard textbook"><h1>${esc(b.title)}</h1>${pages}${links}</article></div>`
 }
 function draw(){
  state=Object.fromEntries(new URLSearchParams(location.hash.slice(1)))
  const s=lessons.get(state.s)
  $('q').value=state.q||''
  app.innerHTML=s?article(s):index()
  document.title=(s?owners.get(s.id).title+' · ':'')+'知识目录'
  if(s)$(s.id).scrollIntoView()
  else if(state.book&&$('book-'+state.book))$('book-'+state.book).scrollIntoView({block:'center'})
  else scrollTo(0,0)
 }
 $('find').onsubmit=e=>e.preventDefault()
 $('q').oninput=e=>{writeURL({q:e.target.value});draw()}
 window.onhashchange=draw
 draw()
}
