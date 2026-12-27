(async({recheck=false,forceFull=false,interview=false,searchTitle='',previousLimit=0,blocked=()=>''}={})=>{
const wait=ms=>new Promise(r=>setTimeout(r,ms)),n=document.querySelector('#noteContainer')
if(!n)return {error:document.body.innerText.slice(0,230)}
const all=(selector,el=n)=>[...el.querySelectorAll(selector)],get=(selector,el=n)=>el?.querySelector(selector),txt=(selector,el=n)=>get(selector,el)?.innerText?.trim()||'',uid=el=>get('a[href*="/user/profile/"]',el)?.pathname?.split('/').pop()||''
const parents=()=>all('.parent-comment'), replies=()=>all('.parent-comment .show-more').filter(x=>/^展开.*回复/.test(x.innerText.trim()))
const title=txt('#detail-title'),content=txt('#detail-desc')
const signals=/招人|招.{0,15}(?:实习|研究员|算法|同学|博士|工程师)|招募|招收|招实习|招聘|内推|直招|急招|捞人|组招|扩招|收简历|缺人|求贤|在招|还有.{0,4}坑|欢迎.{0,5}投|投递方式|投递邮箱|投递渠道|转正|名额|HC|选组|择组|选岗|帮选|求选|求捞|薪资|薪酬|待遇|定薪|谈薪|开奖|工作强度|组内氛围|实习体验|实习感受|避雷|实习总结|实习复盘|面试流程|时间线|timeline|求比较|offer.{0,6}(?:选|对比)|怎么选|有坑|留用|Base.{0,6}(?:北京|上海)|简历.{0,6}(?:发|投)|导师.{0,4}风格/i
const authorID=uid(get('.author-wrapper'))
const full=forceFull||interview&&[searchTitle,title,content].some(s=>signals.test(s))
let commentLimit=full?0:previousLimit===20?20:5
const stats={scrolls:0,expands:0},started=Date.now()
function* visible(){
 for(const p of parents()){
  const top=get('.comment-item',p)
  if(!top)continue
  yield [top,top]
  for(const x of all('.reply-container .comment-item-sub, .sub-comment-list .comment-item',p))yield [top,x]
 }
}
// 探测与保存共用主楼、回复顺序。翻页或展开后也可能首次出现作者回复。
function enough(){
 if(!commentLimit)return false
 let count=0
 for(const [top,x] of visible()){
  count++
  if(count<=5&&x!==top&&authorID&&uid(x)===authorID)commentLimit=20
  if(count>=commentLimit)return true
 }
 return false
}
let fail=0,sc=get('.note-scroller')
for(let round=0;round<24;round++){
 if(blocked())return {error:blocked()}
 if(enough() || (commentLimit===5 && round>=2))break
 const before=parents().length
 if(txt('.comments-container').includes('THE END')||!commentLimit && txt('.interact-container .chat-wrapper .count')==='评论')break
 stats.scrolls++
 if(sc)sc.scrollTop=sc.scrollHeight
 if(sc){await wait(160);sc.scrollTop=sc.scrollHeight}
 await wait(recheck?1100:680)
 fail=parents().length===before?fail+1:0
 if(fail>=(recheck?4:3))break
}
stats.scrollMs=Date.now()-started
for(let round=0;round<18;round++){
 if(blocked())return {error:blocked()}
 if(enough() || (commentLimit===5 && round>=2))break
 const more=replies()
 if(!more.length)break
 for(const x of more.slice(0,commentLimit?1:9)){
  if(blocked())return {error:blocked()}
  if(x.isConnected&&/^展开.*回复/.test(x.innerText.trim())){x.click();stats.expands++;await wait(230)}
 }
 await wait(410)
 if(more.length===1&&more[0]===replies()[0]&&round>6)break
}
stats.expandMs=Date.now()-started-stats.scrollMs
enough()
const items=[]
for(const [top,x] of visible()){
 if(commentLimit && items.length>=commentLimit)break
 const c=get('.content, .note-text',x),userId=uid(x)
 items.push({rank:items.length+1,id:x.id,parent:top.id,author:txt('.name,.user-name',x),userId,is_author:!!userId&&userId===authorID,is_reply:x!==top,reply_to:x===top?'':txt('.nickname',c)||txt('.name',top),text:c?.innerText?.trim()||'',emoji:c?all('img',c).map(i=>i.alt||i.src):[],time:txt('.date,.time',x),likes:txt('.count',x),images:all('img',x).filter(i=>!i.closest('.content,.note-text,.avatar,.author-wrapper')&&!i.classList.contains('avatar-item')&&i.src).map(i=>i.src)})
 }
const count=txt('.comments-container .total')||txt('.interact-container .chat-wrapper .count')
return {url:location.href,title,content,commentLimit,readStats:stats,author:txt('.username'),authorID,date:txt('.note-content .date')||txt('.date'),tags:all('#detail-desc a').map(a=>a.innerText),likes:txt('.interact-container .like-wrapper .count'),collects:txt('.interact-container .collect-wrapper .count'),comments:count,interactCount:txt('.interact-container .chat-wrapper .count'),remaining:replies().map(x=>x.innerText),end:txt('.comments-container').includes('THE END'),slides:[...new Set(all('.swiper-slide').map(e=>e.dataset.swiperSlideIndex))],items}
})(/*DETAIL_OPTIONS*/)
