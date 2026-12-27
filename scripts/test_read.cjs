// 以最小 DOM 模拟页面顺序和动态展开，不加载浏览器。
const fs = require('node:fs')
const assert = require('node:assert/strict')
const vm = require('node:vm')
const reader = fs.readFileSync(__dirname+'/read.js','utf8')
const profile = id => ({pathname:'/user/profile/'+id})
function comment(i, author) {
  return {
    id:'c'+i, querySelectorAll:()=>[],
    querySelector:s=>s.startsWith('a[')?profile(author?'author':'reader'):null
  }
}
async function read({authorRank=0,authorTop=false,length=24,title='',text='',expand=false,...opts}={}) {
  const parents=[]
  for(let i=1;i<=length;i++) {
    const top=comment(i,i===1&&authorTop)
    const replies=[]
    if(i+1===authorRank&&!expand)replies.push(comment(++i,true))
    parents.push({querySelector:()=>top,querySelectorAll:()=>replies,replies})
  }
  let button=expand ? {innerText:'展开回复',isConnected:true,click(){
    parents.at(-1).replies.push(comment(5,true))
    for(let i=6;i<=24;i++)parents.at(-1).replies.push(comment(i,false))
    button=null
  }} : null
  const fields={'.author-wrapper':comment(0,true),'#detail-title':{innerText:title},
    '#detail-desc':{innerText:text},'.comments-container':{innerText:'THE END'}}
  const root={querySelector:s=>fields[s],querySelectorAll:s=>
    s==='.parent-comment'?parents:s==='.parent-comment .show-more'&&button?[button]:[]}
  return vm.runInNewContext(reader.replace('/*DETAIL_OPTIONS*/',JSON.stringify({forceFull:false,interview:true,...opts})),
    {document:{querySelector:()=>root},location:{href:'test'},setTimeout:f=>f()})
}
;(async()=>{
  for(const [options,limit,size] of [
    [{title:'招聘',interview:false},5,5],[{},5,5],[{authorTop:true},5,5],[{authorRank:2},20,20],[{authorRank:5},20,20],
    [{authorRank:6},5,5],[{authorRank:5,length:8},20,8],[{previousLimit:20},20,20],
    [{length:4,expand:true},20,20],[{title:'招聘实习生',authorRank:2},0,24],
    [{text:'转正、薪资和名额'},0,24],[{searchTitle:'选组 HC'},0,24],[{forceFull:true},0,24]
  ]) {
    const result=await read(options)
    assert.equal(result.commentLimit,limit)
    assert.equal(result.items.length,size)
    assert.deepEqual(Array.from(result.items,x=>x.id),Array.from({length:size},(_,i)=>'c'+(i+1)))
    if(options.authorRank===5||options.expand){
      assert.equal(result.items[4].is_reply,true)
      assert.equal(result.items[4].is_author,true)
      assert.equal(result.items[4].parent,'c4')
    }
  }
  console.log('评论读取的 13 个模拟页面均通过')
})().catch(e=>{console.error(e);process.exitCode=1})
