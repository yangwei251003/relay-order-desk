'use strict'
const deskTitle=document.title
let counts=null,alarmTimer,alertSeq=0,fetching=false,tick=0,ring=null,desktopOn=false,popup=null
function badge(id,n){
 const el=$('#'+id)
 el.hidden=!n;el.textContent=n>99?'99+':n||''
}
function syncState(ok){
 const el=$('#sync')
 el.classList.toggle('offline',!ok)
 el.textContent=ok?'自动刷新中':'连接中断，正在重试'
}
function paint(data){
 const o=data.orders,t=data.tickets,total=o.unseen+t.unseen
 badge('orderBadge',o.unseen);badge('ticketBadge',t.unseen);badge('bellCount',total)
 $('#orderCaption').textContent=o.pending+' 待核对 · '+o.unseen+' 未读'
 $('#ticketCaption').textContent=t.pending+' 待处理 · '+t.unseen+' 未读'
 $('#notice').hidden=!total
 const parts=[]
 if(o.unseen){
  const label={created:'1 笔新订单',paid:'1 笔订单已收款',review:'1 笔订单待核对'}
  parts.push(o.unseen===1&&o.latest===o.cursor?label[o.kind]:o.unseen+' 笔订单有新动态')
 }
 if(t.unseen)parts.push(t.unseen+' 条新售后申请')
 const msg=parts.join('，')
 if($('#noticeText').textContent!==msg)$('#noticeText').textContent=msg
 $('#readOrders').hidden=$('#jumpOrders').hidden=!o.unseen
 $('#readTickets').hidden=$('#jumpTickets').hidden=!t.unseen
 document.title=total?'（'+total+'）'+deskTitle:deskTitle
 if(!total)popup?.close()
}
function chime(){
 if(!ring||ring.state!=='running')return
 const ctx=ring
 for(const [note,time] of [[659,0],[880,0.13]]){
  const source=ctx.createOscillator(),gain=ctx.createGain(),now=ctx.currentTime+time
  source.frequency.value=note;gain.gain.setValueAtTime(0,now)
  gain.gain.linearRampToValueAtTime(.07,now+.025)
  gain.gain.exponentialRampToValueAtTime(.0001,now+.32)
  source.connect(gain).connect(ctx.destination);source.start(now);source.stop(now+.33)
 }
}
function attention(labels){
 const banner=$('#notice')
 banner.classList.remove('arriving')
 requestAnimationFrame(()=>{if(bearer)banner.classList.add('arriving')})
 try{chime()}catch{}
 if(desktopOn&&document.hidden&&Notification.permission==='granted'){
  try{
   popup?.close()
   popup=new Notification('序单 · '+labels.join('、'),{body:'工作台有新消息，请登录查看。',icon:'/console/brand.svg',tag:'relay-'+account})
   popup.onclick=()=>{window.focus();popup?.close()}
  }catch{desktopOn=false;preferenceButtons();$('#prefStatus').textContent='当前浏览器不支持桌面弹窗。'}
 }
}
function updateAlerts(data){
 const old=counts
 counts=data;paint(data);syncState(true)
 if(!old)return
 const changes=[],labels=[]
 for(const area of ['orders','tickets']){
  const item=data[area],prev=old[area]
  if(item.latest>prev.cursor)labels.push(types[item.kind])
  if(item.cursor!==prev.cursor||item.unseen!==prev.unseen||item.pending!==prev.pending)changes.push(area)
 }
 if(labels.length)attention(labels)
 if(currentView==='inbox'){
  if(changes.includes('tickets')||tick%3===0)loadTickets(false,true).catch(error)
 }else if(changes.includes('orders')||tick%3===0)refresh(false,false,true).catch(error)
}
async function pollAlerts(){
 if(!bearer||fetching)return
 const n=++alertSeq
 fetching=true
 try{
  const data=await api('alerts')
  if(n===alertSeq&&bearer){tick++;updateAlerts(data)}
 }catch(e){
  if(!bearer)error(e)
  else if(n===alertSeq)syncState(false)
 }finally{if(n===alertSeq)fetching=false}
}
async function markSeen(area,through,all=false){
 if(!through||!bearer)return
 const n=++alertSeq
 fetching=true
 try{
  const data=await api('seen',{area,through,all})
  for(const row of document.querySelectorAll('#'+area+' [data-alert]')){
   const id=Number(row.dataset.alert)
   if(all?id<=through:id===through){
    row.classList.remove('fresh');delete row.dataset.alert;row.querySelector('.freshTag')?.remove()
   }
  }
  if(n===alertSeq&&bearer)updateAlerts(data)
 }finally{if(n===alertSeq)fetching=false}
}
function clearArea(area,label){
 const item=counts?.[area]
 if(item?.unseen&&confirm('将全部 '+item.unseen+' 条'+label+'提醒标为已读？包括筛选条件以外的消息。仅影响你的提醒，业务状态不变。'))
  markSeen(area,item.latest,true).catch(error)
}
function startAlerts(){
 stopAlerts();pollAlerts()
 alarmTimer=setInterval(pollAlerts,5000)
}
function stopAlerts(){
 clearInterval(alarmTimer);alertSeq++;fetching=false;tick=0;counts=null
 paint({orders:{pending:0,unseen:0},tickets:{pending:0,unseen:0}})
 $('#sync').textContent='正在连接';$('#sync').classList.remove('offline')
 $('#notice').classList.remove('arriving');$('#prefStatus').textContent=''
 popup?.close();popup=null;desktopOn=false
 if(ring)ring.close().catch(()=>{})
 ring=null;preferenceButtons()
}
function preferenceButtons(){
 for(const [id,on,label] of [['sound',!!ring,'声音'],['desktop',desktopOn,'通知']]){
  $('#'+id).textContent=(on?'关闭':'开启')+label
  $('#'+id).setAttribute('aria-pressed',String(on))
 }
}
$('#jumpOrders').onclick=()=>{navigate('ledger',true);$('#showOrders').focus()}
$('#jumpTickets').onclick=()=>{navigate('inbox',true);$('#showTickets').focus()}
$('#readOrders').onclick=()=>clearArea('orders','订单')
$('#readTickets').onclick=()=>clearArea('tickets','工单')
$('#preferences').onclick=()=>$('#prefs').showModal()
$('#prefsClose').onclick=()=>$('#prefs').close()
$('#sound').onclick=async()=>{
 const msg=$('#prefStatus')
 msg.textContent=''
 if(ring){ring.close().catch(()=>{});ring=null}
 else{
  try{
   const ctx=new AudioContext()
   ring=ctx;await ctx.resume()
   if(ring===ctx)chime()
  }catch{ring=null;msg.textContent='无法播放声音，请检查浏览器设置。'}
 }
 preferenceButtons()
}
$('#desktop').onclick=async()=>{
 const msg=$('#prefStatus'),session=bearer
 msg.textContent=''
 if(desktopOn){desktopOn=false;popup?.close()}
 else{
  try{
   if(!window.isSecureContext||!('Notification' in window))throw Error()
   const permission=await Notification.requestPermission()
   if(session!==bearer)return
   desktopOn=permission==='granted'
   if(!desktopOn)msg.textContent='未获通知权限，可在浏览器的网站设置中允许通知。'
  }catch{msg.textContent='需要支持桌面通知的浏览器和安全连接。'}
 }
 preferenceButtons()
}
window.addEventListener('focus',pollAlerts)
document.addEventListener('visibilitychange',()=>{if(!document.hidden)pollAlerts()})
