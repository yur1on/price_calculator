import {useEffect, useRef, useState, type ReactNode} from 'react'
import {createPortal} from 'react-dom'
import {CalendarDays, Gauge, X} from 'lucide-react'
import WorkspaceHeader from './WorkspaceHeader'
import OrderNewPage from './OrderNewPage'

type Booking = {id:number;start:string;end:string;client:string;phone:string;device:string;services:string;price:string;status_label:string;minutes:number;created_at:string;order_url:string|null;can_accept:boolean;can_no_show:boolean}
type Bookings = {items:Booking[];statuses:[string,string][];counts:Record<string,number>;page:number;pages:number;total:number}
type Day = {date:string;load:number;effective:number;reserved:number;available:number;percent:number;closed:boolean}
type CapacityForm = {date:string;capacity_minutes:number;reserve_minutes:number;manual_adjustment_minutes:number;is_closed:boolean;note:string;revision:string}
type Capacity = {days:Day[];paused:number;physical:number;can_edit:boolean;form:CapacityForm}
const date = (value:string) => new Date(value.length === 10 ? `${value}T12:00:00` : value).toLocaleDateString('ru-BY')
const time = (value:string) => new Date(value).toLocaleTimeString('ru-BY',{hour:'2-digit',minute:'2-digit'})
const money = (value:string) => `${value.replace('.',',')} BYN`
async function read<T>(url:string, signal?:AbortSignal):Promise<T> {
  const response=await fetch(url,{credentials:'same-origin',signal,headers:{Accept:'application/json'}})
  const data=await response.json().catch(()=>null)
  if (!response.ok || !data) throw new Error(data?.error || 'Не удалось загрузить данные.')
  return data
}
function Dialog({title,onClose,children}:{title:string;onClose:()=>void;children:ReactNode}) {
  const ref=useRef<HTMLElement>(null)
  const closeRef=useRef(onClose);closeRef.current=onClose
  useEffect(()=>{
    const opener=document.activeElement as HTMLElement|null, root=document.getElementById('root'), inert=root?.inert || false, overflow=document.body.style.overflow
    if(root) root.inert=true
    document.body.style.overflow='hidden';ref.current?.focus()
    const key=(event:KeyboardEvent)=>{if(event.key==='Escape'){event.preventDefault();closeRef.current()}
      if(event.key==='Tab'){const nodes=[...(ref.current?.querySelectorAll<HTMLElement>('button:not(:disabled),a[href],input:not(:disabled),select,textarea') || [])];if(event.shiftKey && document.activeElement===nodes[0]){event.preventDefault();nodes.at(-1)?.focus()}else if(!event.shiftKey && document.activeElement===nodes.at(-1)){event.preventDefault();nodes[0]?.focus()}}}
    document.addEventListener('keydown',key)
    return ()=>{document.removeEventListener('keydown',key);if(root)root.inert=inert;document.body.style.overflow=overflow;opener?.focus()}
  },[])
  return createPortal(<div className="repair-intake-overlay" onMouseDown={event=>{if(event.target===event.currentTarget)onClose()}}><section ref={ref} tabIndex={-1} role="dialog" aria-modal="true" aria-label={title} className="repair-finance-dialog payroll-period-dialog"><header className="repair-intake-modal-header"><h2>{title}</h2><button className="repair-intake-close" aria-label="Закрыть" onClick={onClose}><X size={20}/></button></header>{children}</section></div>,document.body)
}
export default function PlanningPage({mode,baseUrl,intakeApiUrl,csrfToken,reactOrdersUrl}:{mode:'appointments'|'capacity';baseUrl:string;intakeApiUrl:string;csrfToken:string;reactOrdersUrl:string}) {
  const api=baseUrl.replace('/react/','/api/planning/')
  const [bookings,setBookings]=useState<Bookings|null>(null),[capacity,setCapacity]=useState<Capacity|null>(null)
  const [error,setError]=useState(''),[notice,setNotice]=useState(''),[retry,setRetry]=useState(0)
  const [q,setQ]=useState(''),[search,setSearch]=useState(''),[period,setPeriod]=useState('all'),[status,setStatus]=useState(''),[page,setPage]=useState(1)
  const [selected,setSelected]=useState<Booking|null>(null),[intake,setIntake]=useState<Booking|null>(null)
  const [selectedDay,setSelectedDay]=useState(''),[draft,setDraft]=useState<CapacityForm|null>(null)
  const [fieldErrors,setFieldErrors]=useState<Record<string,{message:string}[]>>({}),[actionError,setActionError]=useState(''),[busy,setBusy]=useState(false)
  const lock=useRef(false),dirty=useRef(false)
  useEffect(()=>{const controller=new AbortController();setError('')
    const url=mode==='appointments' ? `${api}appointments/?${new URLSearchParams({q,period,status,page:String(page)})}` : `${api}capacity/?${new URLSearchParams({date:selectedDay})}`
    if(mode==='appointments') read<Bookings>(url,controller.signal).then(setBookings).catch(reason=>{if(!controller.signal.aborted)setError(reason.message)})
    else read<Capacity>(url,controller.signal).then(setCapacity).catch(reason=>{if(!controller.signal.aborted)setError(reason.message)})
    return ()=>controller.abort()
  },[api,mode,q,period,status,page,retry,selectedDay])
  async function send(url:string,body:URLSearchParams) {
    const response=await fetch(url,{method:'POST',credentials:'same-origin',headers:{'X-CSRFToken':csrfToken,'Content-Type':'application/x-www-form-urlencoded'},body})
    const data=await response.json().catch(()=>null)
    if(!response.ok){setFieldErrors(data?.errors || {});throw new Error(data?.error || (data?.errors ? 'Проверьте заполнение полей.' : 'Не удалось сохранить изменения.'))}
    window.dispatchEvent(new Event('planning-updated'))
    return data
  }
  async function noShow(row:Booking) {
    if(lock.current || !confirm('Отметить, что клиент не пришёл?'))return
    lock.current=true;setBusy(true);setActionError('')
    try{await send(`${api}appointments/${row.id}/no-show/`,new URLSearchParams());setSelected(null);setNotice('Запись отмечена: клиент не пришёл.');setRetry(value=>value+1)}catch(reason){setActionError((reason as Error).message)}finally{lock.current=false;setBusy(false)}
  }
  function closeDraft(){if(lock.current)return;if(dirty.current && !confirm('Закрыть без сохранения изменений?'))return;setDraft(null);dirty.current=false}
  function update<K extends keyof CapacityForm>(key:K,value:CapacityForm[K]){dirty.current=true;setDraft(current=>current && {...current,[key]:value})}
  async function save(){if(!draft || lock.current)return;lock.current=true;setBusy(true);setActionError('');setFieldErrors({})
    try{const body=new URLSearchParams();Object.entries(draft).forEach(([key,value])=>{if(key!=='is_closed')body.set(key,String(value));else if(value)body.set(key,'on')});await send(`${api}capacity/`,body);setDraft(null);dirty.current=false;setNotice('Мощность дня сохранена.');setRetry(value=>value+1)}catch(reason){setActionError((reason as Error).message)}finally{lock.current=false;setBusy(false)}}
  return <div className="repair-planning-page">
    <WorkspaceHeader icon={mode==='appointments'?CalendarDays:Gauge} title={mode==='appointments'?'Записи на ремонт':'Загрузка мастерской'} description={mode==='appointments'?'Онлайн-записи клиентов и приём устройств':'Прогноз учитывает активные ремонты и онлайн-записи'}/>
    {error && <div className="repair-panel repair-error" role="alert">{error}<button className="repair-action" onClick={()=>setRetry(value=>value+1)}>Повторить</button></div>}
    {notice && <p className="planning-notice" role="status">{notice}</p>}
    {mode==='appointments' && <>
      {bookings && <div className="planning-stats">{[['today','Сегодня'],['tomorrow','Завтра'],['waiting','Ожидают'],['overdue','Просрочены']].map(([key,label])=><button className="repair-panel" key={key} onClick={()=>{setPeriod(key==='waiting'?'upcoming':key==='overdue'?'past':key);setStatus(key==='overdue'?'new':'');setPage(1)}}><small>{label}</small><strong>{bookings.counts[key]}</strong></button>)}</div>}
      <form className="repair-panel planning-filters" onSubmit={event=>{event.preventDefault();setQ(search);setPage(1)}}><input aria-label="Поиск записей" placeholder="Клиент, телефон, устройство или номер ремонта" value={search} onChange={event=>setSearch(event.target.value)}/><select aria-label="Период записей" value={period} onChange={event=>{setPeriod(event.target.value);setPage(1)}}>{[['all','Все записи'],['upcoming','Предстоящие'],['today','Сегодня'],['tomorrow','Завтра'],['past','Прошедшие'],['cancelled','Отменённые'],['no_show','Не пришли'],['converted','Приняты в ремонт']].map(([value,label])=><option key={value} value={value}>{label}</option>)}</select><select aria-label="Статус записи" value={status} onChange={event=>{setStatus(event.target.value);setPage(1)}}><option value="">Все статусы</option>{bookings?.statuses.map(([value,label])=><option value={value} key={value}>{label}</option>)}</select><button className="repair-payroll-action">Найти</button></form>
      <section className="repair-panel planning-bookings"><div className="repair-section-head"><h2>Записи клиентов</h2><small>{bookings ? `Всего: ${bookings.total}` : 'Загрузка…'}</small></div><div className="payroll-table-wrap"><table className="payroll-table"><thead><tr><th>Дата и время</th><th>Клиент</th><th>Устройство / услуги</th><th>Стоимость</th><th>Статус</th><th/></tr></thead><tbody>{bookings?.items.map(row=><tr key={row.id}><td><strong>{date(row.start)}</strong><small>{time(row.start)}–{time(row.end)}</small></td><td><strong>{row.client}</strong><small>{row.phone}</small></td><td><strong>{row.device}</strong><small>{row.services}</small></td><td>{money(row.price)}</td><td><span className="planning-status">{row.status_label}</span></td><td><button className="repair-action" onClick={()=>{setSelected(row);setActionError('')}}>Открыть</button></td></tr>)}</tbody></table></div>{bookings?.items.length===0 && <p className="repair-payroll-note">По выбранным условиям записей нет.</p>}{bookings && bookings.pages>1 && <div className="repair-pagination"><button disabled={page<=1} onClick={()=>setPage(value=>value-1)}>Назад</button><span>{page} / {bookings.pages}</span><button disabled={page>=bookings.pages} onClick={()=>setPage(value=>value+1)}>Далее</button></div>}</section>
    </>}
    {mode==='capacity' && capacity && <>
      <div className="planning-stats">{[['План на сегодня',`${capacity.days[0].load} мин`],['Доступная мощность',`${capacity.days[0].effective} мин`],['На паузе',capacity.paused],['Физически в сервисе',capacity.physical]].map(([label,value])=><div className="repair-panel" key={label}><small>{label}</small><strong>{value}</strong></div>)}</div>
      <section className="repair-panel planning-forecast"><div className="repair-section-head"><div><h2>Прогноз на 7 дней</h2><p className="repair-payroll-note">Нагрузка и свободный резерв времени по рабочим дням</p></div><div className="planning-date-action"><label>Настройки дня<input type="date" value={capacity.form.date} onChange={event=>setSelectedDay(event.target.value)}/></label>{capacity.can_edit && <button className="repair-payroll-action" onClick={()=>{setDraft({...capacity.form});setActionError('');setFieldErrors({});dirty.current=false}}>Настроить день</button>}</div></div><div className="payroll-table-wrap"><table className="payroll-table"><thead><tr><th>День</th><th>Загрузка</th><th>Записи</th><th>Мощность</th><th>Свободно</th></tr></thead><tbody>{capacity.days.map(day=><tr key={day.date}><td><strong>{date(day.date)}</strong>{day.closed && <small>День закрыт</small>}</td><td><div className={`planning-meter${day.percent>100?' is-overloaded':''}`}><span style={{width:`${Math.min(day.percent,100)}%`}}/></div><small>{day.load} мин · {day.percent}%</small></td><td>{day.reserved} мин</td><td>{day.effective} мин</td><td>{day.available} мин</td></tr>)}</tbody></table></div></section>
    </>}
    {selected && !intake && <Dialog title={`Запись №${selected.id}`} onClose={()=>{if(!lock.current)setSelected(null)}}><div className="payroll-detail-body"><div className="planning-detail-grid"><section><h3>Клиент</h3><strong>{selected.client}</strong><p><a href={`tel:${selected.phone.replace(/[^+\d]/g,'')}`}>{selected.phone}</a></p><h3>Приём</h3><p>{date(selected.start)} · {time(selected.start)}–{time(selected.end)}</p><span className="planning-status">{selected.status_label}</span></section><section><h3>{selected.device}</h3><p>{selected.services}</p><p>Стоимость: <strong>{money(selected.price)}</strong></p><p>Резерв работы: {selected.minutes} мин</p><small>Создана {date(selected.created_at)}</small></section></div>{actionError && <p role="alert" className="repair-error">{actionError}</p>}<div className="planning-dialog-actions">{selected.can_no_show && <button className="repair-action" disabled={busy} onClick={()=>void noShow(selected)}>Не пришёл</button>}{selected.order_url && <a className="repair-payroll-action" href={selected.order_url}>Открыть ремонт</a>}{selected.can_accept && <button className="repair-payroll-action" disabled={busy} onClick={()=>setIntake(selected)}>Принять в ремонт</button>}</div></div></Dialog>}
    {intake && <OrderNewPage apiUrl={`${api}appointments/${intake.id}/intake/`} clientApiUrl={intakeApiUrl} createUrl={`${api}appointments/${intake.id}/intake/`} reactOrdersUrl={reactOrdersUrl} legacyCreateUrl="" csrfToken={csrfToken} onClose={()=>setIntake(null)} onDirtyChange={()=>{}}/>}
    {draft && <Dialog title={`Мощность дня · ${date(draft.date)}`} onClose={closeDraft}><form className="repair-finance-form" onSubmit={event=>{event.preventDefault();void save()}}><div className="payroll-date-grid">{[['capacity_minutes','Мощность, минут'],['reserve_minutes','Резерв, минут'],['manual_adjustment_minutes','Корректировка, минут']].map(([key,label])=><label key={key}>{label}<input type="number" required disabled={busy} min={key==='manual_adjustment_minutes'?undefined:0} value={draft[key as keyof CapacityForm] as number} onChange={event=>update(key as 'capacity_minutes',Number(event.target.value))}/>{fieldErrors[key]?.map((row,index)=><small className="repair-error" key={index}>{row.message}</small>)}</label>)}</div><label className="payroll-confirmation"><input type="checkbox" checked={draft.is_closed} disabled={busy} onChange={event=>update('is_closed',event.target.checked)}/>День закрыт для записи</label><label>Комментарий<textarea maxLength={255} value={draft.note} disabled={busy} onChange={event=>update('note',event.target.value)}/></label>{actionError && <p role="alert" className="repair-error">{actionError}</p>}<div className="crm-actions"><button type="button" className="repair-action" onClick={closeDraft} disabled={busy}>Отмена</button><button className="repair-action" disabled={busy}>{busy?'Сохранение…':'Сохранить настройки'}</button></div></form></Dialog>}
  </div>
}
