'use strict'
const panel=$('#case')
let ticket=null,cursor=null,loaded=1,mailOnline=false,states={},blobUrl='',viewId=0,inboxSeq=0
function releaseProof(){
 if(blobUrl)URL.revokeObjectURL(blobUrl)
 blobUrl='';$('#photo').removeAttribute('src');$('#full').removeAttribute('href')
}
function resetCase(){
 viewId++;ticket=null;releaseProof()
 for(const id of ['issue','email','caseState','actionMessage','ticketTitle'])$('#'+id).textContent=''
 $('#mailto').removeAttribute('href');$('#answer').value='';$('#caseBody').hidden=true
}
function navigation(support){
 $('#business').hidden=support;$('#inbox').hidden=!support
 $('#showPlans').setAttribute('aria-pressed',String(!support))
 $('#showTickets').setAttribute('aria-pressed',String(support))
}
function clearTickets(){
 inboxSeq++;if(panel.open)panel.close();resetCase()
 $('#tickets').replaceChildren();$('#unread').textContent='';$('#state').value=''
 cursor=null;loaded=1;navigation(false)
}
async function loadTickets(more=false){
 if(!bearer)return
 const seq=++inboxSeq
 if(!more&&loaded>1&&!$('#inbox').hidden)return
 const url='tickets?state='+encodeURIComponent($('#state').value)+(more&&cursor?'&before='+cursor:'')
 const r=await api(url)
 if(seq!==inboxSeq||!bearer)return
 states=r.states;mailOnline=r.mail
 $('#unread').textContent=r.count||''
 $('#mail').textContent=r.mail?'邮件服务已配置。发送前请核对收件人。':'暂未配置邮件服务。可在工单内使用本机邮箱回复，再手动标记办结。'
 if($('#state').options.length===1){
  for(const [key,label] of Object.entries(states))$('#state').add(new Option(label,key))
 }
 const list=$('#tickets')
 if(!more){list.replaceChildren();loaded=1}else loaded++
 if(!r.tickets.length&&!more)append(list,'div','暂无符合条件的工单','empty')
 for(const item of r.tickets){
  const row=append(list,'button','','ticketRow')
  append(row,'b',item.number);append(row,'span',stamp(item.created));append(row,'span',states[item.status],'tag '+(item.status=='new'?'open':''))
  append(row,'span','查看详情 →')
  row.onclick=()=>openTicket(item.number)
 }
 cursor=r.next;$('#more').hidden=!cursor
}
function restartList(){
 loaded=1;loadTickets().catch(error)
}
$('#showTickets').onclick=()=>{navigation(true);restartList()}
$('#showPlans').onclick=()=>{navigation(false);refresh().catch(error)}
$('#state').onchange=restartList
$('#ticketRefresh').onclick=restartList
$('#more').onclick=()=>loadTickets(true).catch(error)
$('#dismiss').onclick=()=>panel.close()
panel.onclose=resetCase
function populate(row){
 ticket=row;$('#ticketTitle').textContent=row.number
 $('#caseState').textContent=states[row.status]+' · '+stamp(row.created)
 $('#caseBody').hidden=false;$('#issue').textContent=row.issue;$('#email').textContent=row.email
 $('#mailto').href='mailto:'+encodeURIComponent(row.email).replace('%40','@')+'?subject='+encodeURIComponent('序单 · 售后回复 '+row.number)
 $('#answer').value=row.answer||''
 const canSend=mailOnline&&['new','handling'].includes(row.status)
 $('#replyPanel').hidden=!mailOnline;$('#answer').disabled=!canSend;$('#reply').hidden=!canSend
 $('#take').hidden=['handling','sending'].includes(row.status)
 $('#take').textContent=['closed','replied'].includes(row.status)?'重新跟进':row.status==='unknown'?'已核实发件记录，重新跟进':'跟进处理'
 $('#finish').hidden=['closed','sending'].includes(row.status)
 $('#full').title='点击查看完整凭证'
}
async function openTicket(number){
 resetCase()
 const n=viewId
 $('#ticketTitle').textContent=number;$('#caseState').textContent='正在载入工单…'
 panel.showModal()
 try{
  const row=await api('tickets/'+number)
  if(!panel.open||n!==viewId||!bearer)return
  populate(row)
  const res=await fetch('/manage/tickets/'+number+'/photo',{cache:'no-store',headers:{Authorization:'Bearer '+bearer}})
  if(!res.ok)throw Error('凭证读取失败，请重新登录后查看。')
  const blob=await res.blob()
  if(!panel.open||n!==viewId||!bearer)return
  blobUrl=URL.createObjectURL(blob)
  $('#photo').src=blobUrl;$('#full').href=blobUrl
 }catch(e){if(n===viewId)$('#caseState').textContent=e.message}
}
async function handle(operation){
 const n=viewId
 if(!ticket||!bearer)return
 const path='tickets/'+ticket.number, version=ticket.version
 const text=operation==='reply'?$('#answer').value.trim():''
 const msg=$('#actionMessage')
 if(operation==='reply'&&!text){msg.textContent='请先填写回复内容。';return}
 if(operation==='reply'&&!confirm('确认将这封邮件发送至 '+ticket.email+' ？'))return
 if(operation==='closed'&&!confirm('确认已处理此问题？标记办结不会自动发邮件。'))return
 const controls=[...document.querySelectorAll('.caseActions button')]
 controls.forEach(x=>x.disabled=true)
 msg.textContent=operation==='reply'?'正在提交至邮件服务…':'正在更新…'
 try{
  const result=await api(path,{operation,version,text})
  if(n===viewId&&bearer){populate(result);msg.textContent=operation==='reply'?'发信服务器已接收邮件。':'处理状态已更新。'}
 }catch(e){
  if(n===viewId){msg.textContent=e.message
   try{const fresh=await api(path);if(n===viewId&&fresh.version!==version)populate(fresh)}catch{}
  }
 }finally{
  controls.forEach(x=>x.disabled=false);restartList()
 }
}
$('#reply').onclick=()=>handle('reply')
$('#take').onclick=()=>handle('handling')
$('#finish').onclick=()=>handle('closed')
