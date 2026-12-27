// 所有筛选状态均可复制为本地链接。公司归属来自经历，批次仅用于查找首次收录。
const unique=a=>[...new Set(a.filter(v=>v!==null&&v!==undefined&&v!==''))]
const companyNames=firms.map(f=>f.name)
const all=(items,fn)=>unique(items.flatMap(fn))
const groupBy=(items,key)=>{
 const groups=new Map()
 for(const item of items){
  const k=item[key]
  if(!groups.has(k))groups.set(k,[])
  groups.get(k).push(item)
 }
 return groups
}
const select=(key,label,values)=>`<select aria-label="${esc(label)}" data-key="${key}"><option value="">${esc(label)}</option>${unique([...values,state[key]]).map(v=>`<option value="${esc(v)}" ${String(state[key])===String(v)?'selected':''}>${esc(v)}</option>`).join('')}</select>`
const contains=(text,words)=>words.every(w=>clean(text).includes(w))
const sourceLink=(n,view='summary')=>ref(to({n,view}),id(n))
function related(company){
 if(!companyNames.includes(company))return ''
 return `<div class="byline companylinks"><b>${esc(company)}</b>${['notes','bank','intel','jobs'].filter(k=>k!==mode).map(k=>ref(link(k,{company}),names[k])).join('')}</div>`
}
function pageList(list,title,render,limit=pageSize){
 const pages=Math.ceil(list.length/limit)||1
 const current=Math.min(pages,Math.max(1,parseInt(state.page)||1))
 const start=(current-1)*limit
 const button=(n,t)=>`<button class="secondary" data-page="${n}" ${n<1||n>pages?'disabled':''}>${t}</button>`
 const pager=pages>1?`<div>${button(current-1,'上一页')} ${current} / ${pages} ${button(current+1,'下一页')}</div>`:''
 return `<div class="between results"><span aria-live="polite">${title}</span>${pager}</div><section class="box catalog">${list.slice(start,start+limit).map(render).join('')||'<p class="empty muted">没有匹配的记录，可清空筛选后重试。</p>'}</section>${mode==='bank'&&pager?'<div class="bottompages">'+pager+'</div>':''}`
}
const levels=['P0','P1','P2','P3','待分级','仅参考']
const studyItems=data.study?.items||{}
const gradeOf=q=>studyItems[q.code]?.level||(q.sources.some(s=>s.origin!=='参考题单')?'待分级':'仅参考')
const inlineText=text=>text.split(/(`[^`\n]+`|\*\*[^*\n]+\*\*)/g).map((piece,i)=>
 i%2===0?esc(piece):piece[0]==='`'?'<code>'+esc(piece.slice(1,-1))+'</code>':'<strong>'+esc(piece.slice(2,-2))+'</strong>').join('')
function answerText(body){
 return body.split(/^```[^\n]*\n?/m).map((block,i)=>{
  if(i%2)return '<pre tabindex="0"><code>'+esc(block.trimEnd())+'</code></pre>'
  return block.trim().replace(/^(#{2,4} [^\n]+)\n(?=\S)/gm,'$1\n\n').split(/\n\s*\n/).filter(Boolean).map(p=>{
   if(/^\|[^\n]+\n\|[ :|-]+\|/.test(p))return tableHTML(p)
   if(/^#{2,4} /.test(p))return '<h4>'+inlineText(p.replace(/^#+ /,''))+'</h4>'
   if(p.split('\n').every(l=>l.startsWith('- ')))return '<ul>'+p.split('\n').map(l=>'<li>'+references(l.slice(2))+'</li>').join('')+'</ul>'
   return '<p>'+references(p)+'</p>'
  }).join('')
 }).join('')
}
function references(line){
 let out='',pos=0
 for(const match of line.matchAll(/\[([^\]\n]+)\]\((https?:\/\/[^\s)]+)\)|(https?:\/\/[^\s\u3000-\u9fff，。；：、（）【】)`]+)/g)){
  const url=match[2]||match[3]
  out+=inlineText(line.slice(pos,match.index))+'<a href="'+esc(url)+'" rel="noreferrer" target="_blank">'+esc(match[1]||url)+'</a>'
  pos=match.index+match[0].length
 }
 return out+inlineText(line.slice(pos))
}
function studyCard(q){
 const m=studyItems[q.code]||{}, meta=m.meta||{}
 const show=state.read==='1'||(state.code&&!state.read)
 const badges={P0:'essential',P1:'green',P2:'blue'}
 const notes=unique([m.note,...(meta['核查']||[])])
 const extra=(label,lines,cls='')=>lines?.length?`<div class="annotation ${cls}"><b>${label}</b><div>${lines.map(references).join('<br>')}</div></div>`:''
 const guide=relatedLessons(q.code,show)
 const detail=answerText(m.body||'')
 const content=detail+guide
 const answer=m.body||guide?`<details class="answer" ${show?'open':''}><summary>${guide?'知识讲解与本题分析':'参考答案'}</summary>
 <div class="prose">${content}${extra('需本人确认',meta['需本人确认'],'personal')}${extra('出处',meta['出处'])}${extra('测试',meta['测试'])}${extra('答案核验',meta['核验'])}</div></details>`:''
 return `<article class="studycard" id="item-${q.code}"><div class="byline">${pill(q.level,badges[q.level])}<a class="codeid" href="#${q.code}">${q.code}</a><small>${esc(q.section)}　/　${esc(q.topic)}</small>${m.stale&&!completed.has(q.code)?pill('题干或问法变动 · 待复核','amber'):''}${!answer&&m.level?pill('待撰写'):''}${meta['需本人确认']?pill('含待确认事实','amber'):''}</div>
 <h3><a href="#${q.code}">${esc(q.title)}</a></h3>
 ${m.why?'<p class="why">'+esc(m.why)+'</p>':''}
 ${answer}
 <details class="sources" ${state.code?'open':''}><summary>原始问法 · ${q.posts} 篇面经${q.evidence<q.posts?'（合并相似题源后 '+q.evidence+' 组）':''} · ${q.sources.length} 条　${esc(unique(q.sources.map(s=>s.origin)).join('、'))}</summary>
 ${extra('题意核查',notes)}
 ${q.sources.map(s=>`<div class="question"><div class="byline">${pill(s.origin,s.origin==='参考题单'?'amber':'green')}${esc(s.team)} ${sourceLink(s.n,'questions')} <small>${esc([s.round,s.tag,s.voice,s.wording,s.source].filter(Boolean).join(' · '))}</small></div><p>${esc(s.text)}</p>${s.context&&s.context!=='未披露'?`<small>${esc(s.context)}</small>`:''}</div>`).join('')}
 <div class="question">${ref(link('bank',{code:q.code}),'查看这道题的所有来源')}</div></details></article>`
}
function bankView(words){
 shown.clear()
 const pool=data.bank.flatMap(q=>q.sources).filter(s=>!state.company||s.origin===state.company)
 const options=select('company','题源公司',[...companyNames,'未明确','参考题单'])+select('team','题源团队',all(pool,s=>s.team))+
  select('section','技术模块',all(data.bank,q=>q.section))+select('kind','题目范围',['合并对照','多篇面经','仅参考','本批新题','本批补源','需本人确认'])+
  select('batch','首次收录批次',[...batches].reverse())+select('order','按优先级',['按面经篇数','按问法数量','按模块题号'])
 const batch=state.batch?batches.indexOf(state.batch):batches.length-1
 const selected=[]
 for(const q of data.bank){
  if((state.code&&q.code!==state.code)||(state.section&&q.section!==state.section))continue
  let sources=q.sources.filter(s=>(!state.company||s.origin===state.company)&&(!state.team||s.team===state.team))
  if(!sources.length)continue
  const earlier=q.sources.some(s=>s.first!=null&&s.first<batch)
  if(state.kind==='本批新题'&&earlier||state.kind==='本批补源'&&!earlier)continue
  if(state.batch||state.kind?.startsWith('本批'))sources=sources.filter(s=>s.first===batch)
  if(!sources.length)continue
  const ids=unique(sources.filter(s=>s.origin!=='参考题单').map(s=>s.n)), posts=ids.length
  const level=gradeOf(q), evidence=unique(ids.map(n=>data.study?.related?.[n]||n)).length
  if(state.kind==='合并对照'&&sources.length<2||state.kind==='多篇面经'&&posts<2||state.kind==='仅参考'&&level!=='仅参考')continue
  if(state.kind==='需本人确认'&&!studyItems[q.code]?.meta?.['需本人确认'])continue
  if(words.length&&!contains([q.code,q.section,q.topic,q.title,...sources.flatMap(s=>[s.text,s.origin,s.team,s.context,'#'+s.n])].join(' '),words))continue
  selected.push({...q,sources,posts,evidence,level})
 }
 const matches=selected.filter(q=>!state.level||q.level===state.level)
 const priority=(a,b)=>levels.indexOf(a.level)-levels.indexOf(b.level)||b.evidence-a.evidence
 matches.sort((a,b)=>(!state.order?priority(a,b):state.order==='按模块题号'?0:state.order==='按问法数量'?b.sources.length-a.sources.length:b.posts-a.posts)||a.code.localeCompare(b.code,'en',{numeric:true}))
 const total=matches.reduce((n,q)=>n+q.sources.length,0)
 const count=matches.filter(q=>studyItems[q.code]?.body).length
 const reading=state.read==='1'||(state.code&&!state.read)
 const toggle=`<button class="secondary" id="readmode" aria-pressed="${!!reading}">${reading?'折叠自测':'连续读答案'}</button>`
 const tabs=['',...levels].map(l=>`<button class="tab ${(state.level||'')===l?'on':''}" data-level="${l}" aria-pressed="${(state.level||'')===l}">${l||'全部'} <b>${l?selected.filter(q=>q.level===l).length:selected.length}</b></button>`).join('')
 const banner=`<div class="studybar between">${state.code?ref(link('bank'),'返回全部题目'):'<div class="tabs">'+tabs+'</div>'}<div class="row"><a class="secondary" href="知识目录.html">知识目录</a><a class="primary" href="#level=P0&read=1">${icon('book')}P0 连读</a>${count?toggle:''}</div></div>`
 const title=`<b>${matches.length}</b> 道标准题　·　${count} 份答案　·　${matches.filter(q=>completed.has(q.code)).length} 题有关联讲解　·　${total} 条问法`
 const list=pageList(matches,title,studyCard,reading&&state.level?matches.length||1:pageSize)
 return [options,banner+list+`<p class="muted">面经按笔记去重，不含参考题单。同级优先看来源多的题。本批默认最近一批，按笔记首次收录时间划分。</p>${ref('题库总结.html','复习路线与模块统计')}`]
}
function intelView(words){
 const company=state.company
 const names=company?[company,...(state.compare&&state.compare!==company?[state.compare]:[])]:companyNames
 const teams=all(data.intel.filter(a=>!company||a.company===company),a=>a.team)
 const options=select('company','全部公司',companyNames)+
   (company?select('compare','对比另一家公司',companyNames.filter(c=>c!==company)):'')+
   (!state.compare?select('team','公司汇总 / 选择团队',teams):'')+select('topic','情报主题',data.topics)+select('kind','结论类型',all(data.intel,a=>a.kind))
 const items=data.intel.filter(a=>names.includes(a.company)&&a.team===(state.team||'')&&(!state.topic||a.topic===state.topic)&&(!state.kind||a.kind===state.kind)&&contains([a.company,a.team,a.topic,a.content,...a.refs.map(r=>'#'+r[0])].join(' '),words))
 const entry=a=>`<div class="fact"><div class="byline">${pill(a.kind,['待核实','说法分歧'].includes(a.kind)?'amber':'green')}<small>${esc(a.topic)}</small></div><p>${esc(a.content)}</p><div class="byline">${a.refs.map(([n,proof,date,voice])=>`<span class="row">${sourceLink(n)}<small>${esc([date,voice,proof].filter(Boolean).join(' · '))}</small></span>`).join('')}</div></div>`
 if(state.compare&&company){
  const topics=state.topic?[state.topic]:data.topics.filter(t=>items.some(i=>i.topic===t))
  return [options,`<p class="muted">按相同主题并排展示两家公司的汇总，缺少资料的项目保留空缺。</p>${topics.map(t=>`<h2 style="margin-top:18px">${esc(t)}</h2><div class="split">${names.map(name=>`<section class="box comparison catalog"><h2>${esc(name)}</h2><div class="resultblock">${items.filter(a=>a.company===name&&a.topic===t).map(entry).join('')||'暂无匹配资料'}</div></section>`).join('')}</div>`).join('')||'<p class="empty">暂无匹配资料</p>'}`]
 }
 const grouped=groupBy(items,'company')
 const groups=names.filter(n=>grouped.has(n))
 const list=pageList(groups,`<b>${groups.length}</b> 家公司　·　${items.length} 条结论`,name=>{
  const records=grouped.get(name)
  const topics=groupBy(records,'topic')
  return `<div class="resultblock"><div class="between"><h2>${esc(name)} ${esc(state.team)}</h2>${company?'':ref(link('intel',{company:name}),'查看公司')}</div>
   ${data.topics.filter(t=>topics.has(t)).map(t=>`<details ${state.topic||words.length?'open':''}><summary><b>${esc(t)}</b>　<small>${topics.get(t).length} 条</small></summary><div class="pad">${topics.get(t).map(entry).join('')}</div></details>`).join('')}</div>`})
 return [options,`<p class="muted">默认展示公司层面的汇总。选定公司后可切换团队，或选择另一家公司对比。</p>${list}`]
}
function jobView(words){
 const now=new Date(),today=[now.getFullYear(),String(now.getMonth()+1).padStart(2,'0'),String(now.getDate()).padStart(2,'0')].join('-')
 const jobs=data.jobs.map(j=>{
  let status=j.status
  if(!j.blocked&&!['已截止','已招满'].includes(status)){
   if(j.deadline&&j.deadline<today)status='已过期'
   else if(status==='在招'&&j.recheck&&j.recheck<=today)status='待复核'
  }
  return {...j,status}
 })
 const fields={direction:'研究方向',cohort:'面向届别',duration:'时间要求',qualifications:'岗位要求',conversion:'留用情况',channel:'投递渠道',instructions:'投递说明',advice:'匹配建议',deadline:'截止日期',recheck:'复核日期'}
 const options=select('company','全部公司',companyNames)+select('team','招聘团队',all(jobs.filter(j=>!state.company||j.company===state.company),j=>j.team))+
 select('category','岗位类型',all(jobs,j=>j.category))+select('status','招聘状态',all(jobs,j=>j.status))+select('fit','匹配程度',all(jobs,j=>j.fit))
 const results=jobs.filter(j=>['company','team','category','status','fit','job'].every(k=>!state[k]||String(j[k])===state[k])&&contains([j.company,j.team,j.role,j.city,j.category,...Object.keys(fields).map(k=>j[k])].join(' '),words))
 const order=['在招','待复核','待核实','待重审','已截止','已招满','已过期']
 results.sort((a,b)=>order.indexOf(a.status)-order.indexOf(b.status))
 const list=pageList(results,`<b>${results.length}</b> 个岗位　·　${results.filter(j=>j.status==='在招').length} 个在招`,j=>`<details ${state.job?'open':''}><summary>
 <div class="byline">${pill(j.status,j.status==='在招'?'green':j.status.startsWith('待')?'amber':'')}${pill(j.fit)}<b>${esc(j.company)}</b>${esc(j.team)}<small>机会 ${j.job}</small></div>
 <h3>${esc(j.role)}</h3><small>${esc([j.category,j.city,j.cohort,j.voice,j.signal_date||j.published].filter(Boolean).join(' · '))}</small></summary>
 <div class="resultblock">${j.blocked?'<p>资料待重审，请先核对原帖。</p>':''}<dl>${Object.entries(fields).filter(([k])=>j[k]).map(([k,label])=>`<dt>${label}</dt><dd>${esc(j[k])}</dd>`).join('')}</dl>
 <div class="byline">${j.refs.map(([n,proof])=>sourceLink(n)+`<small>${esc(proof)}</small>`).join('')}</div></div></details>`)
 return [options,`<p class="muted">明确招募满 7 天转为待复核。优先级表示个人匹配程度，申请前请核对最新名额。</p>${list}`]
}
function explore(){
 const draw=()=>{
  $('q').value=state.q||''
  const words=clean(state.q||'').split(/\s+/).filter(Boolean)
  const [filters,content]=({intel:intelView,bank:bankView,jobs:jobView})[mode](words)
  $('app').innerHTML=`<section class="box pad"><div class="facetbar">${filters}<button class="secondary" id="reset">清空筛选</button></div>${related(state.company)}</section><div style="margin-top:15px">${content}</div>`
 }
 const update=params=>{
  state={...state,page:1,focus:'',...params}
  writeURL(state)
  draw()
 }
 const routeView=()=>{
  const raw=location.hash.slice(1)
  state=Object.fromEntries(new URLSearchParams(raw))
  if(mode==='bank'&&/^[A-Za-z]+\d+$/.test(raw))state={code:raw.toUpperCase()}
  if(mode==='bank'&&/^[A-Z]+$/.test(raw)){
   const section=data.bank.find(q=>q.code.replace(/\d+$/,'')===raw)?.section
   if(section)state={section}
  }
  if(mode==='bank'&&['new','updated'].includes(raw))state=raw==='new'?{kind:'本批新题'}:{batch:batches.at(-1)}
  draw()
  if(mode==='bank'){
   const card=$('item-'+state.focus)
   if(card){card.querySelector('.answer')?.setAttribute('open','');card.scrollIntoView()}
   else window.scrollTo(0,0)
  }
 }
 $('find').onsubmit=e=>e.preventDefault()
 $('q').oninput=e=>update({q:e.target.value,code:'',job:''})
 $('app').onchange=e=>{
  const key=e.target.dataset.key
  if(!key)return
  const params={[key]:e.target.value,code:'',job:''}
  if(key==='company')Object.assign(params,{compare:'',team:''})
  if(key==='compare')params.team=''
  update(params)
  document.querySelector('[data-key="'+key+'"]')?.focus({preventScroll:true})
 }
 $('app').onclick=e=>{
  const level=e.target.closest('[data-level]')
  if(level)update({level:level.dataset.level})
  if(e.target.id==='readmode'){
   const read=e.target.getAttribute('aria-pressed')==='true'?'0':'1'
   update({read})
   $('readmode')?.focus({preventScroll:true})
  }
  if(e.target.id==='reset'){state={};update({})}
  if(e.target.dataset.page){update({page:e.target.dataset.page});$('app').scrollIntoView()}
 }
 window.onhashchange=routeView
 routeView()
}
