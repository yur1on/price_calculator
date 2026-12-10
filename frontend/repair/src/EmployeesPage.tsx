import {useEffect, useRef, useState, type FormEvent} from 'react'
import {createPortal} from 'react-dom'
import {Plus, Search, Users, ShieldCheck, Wrench, X} from 'lucide-react'
import WorkspaceHeader from './WorkspaceHeader'

type Member = {id: number; name: string; email: string; role: string; role_label: string;
  status: string; status_label: string; active: boolean; joined_at: string; percent?: string;
  active_permissions?: string[]; can_reactivate?: boolean;
  pay_interval_days?: number | null; pay_schedule_start?: string | null;
  permissions?: {code: string; label: string; active: boolean}[]}
type Page = {page: number; total: number; total_pages: number; has_next: boolean; has_previous: boolean}
type Listing = {items: Member[]; pagination: Page}

async function read<T>(url: string, signal: AbortSignal): Promise<T> {
  const response = await fetch(url, {credentials: 'same-origin', signal, headers: {'Accept': 'application/json'}})
  if (!response.ok) throw new Error(response.status === 403 ? 'Доступ к сотрудникам запрещён.' : 'Не удалось загрузить сотрудников.')
  return response.json() as Promise<T>
}

const date = (value: string) => new Date(value).toLocaleDateString('ru-RU')

function StaffModal({apiUrl, csrfToken, onClose, onSaved}: {apiUrl: string; csrfToken: string;
  onClose: () => void; onSaved: (message: string) => void}) {
  const [email, setEmail] = useState('')
  const [role, setRole] = useState('master')
  const [errors, setErrors] = useState<Record<string, string[]>>({})
  const [submitError, setSubmitError] = useState('')
  const [pending, setPending] = useState(false)
  const locked = useRef(false)
  const dirty = useRef(false)
  const dialog = useRef<HTMLDivElement>(null)

  useEffect(() => {
    const opener = document.activeElement instanceof HTMLElement ? document.activeElement : null
    const root = document.getElementById('root')
    const oldInert = root?.inert ?? false
    const oldOverflow = document.body.style.overflow
    if (root) root.inert = true
    document.body.style.overflow = 'hidden'
    dialog.current?.querySelector<HTMLButtonElement>('.repair-intake-close')?.focus()
    return () => {if (root) root.inert = oldInert; document.body.style.overflow = oldOverflow; requestAnimationFrame(() => opener?.focus())}
  }, [])

  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      if (event.key === 'Escape') {event.preventDefault(); requestClose(); return}
      if (event.key !== 'Tab') return
      const items = [...(dialog.current?.querySelectorAll<HTMLElement>('button:not([disabled]), input:not([disabled]), select:not([disabled])') ?? [])]
        .filter(item => item.getClientRects().length > 0)
      if (!items.length) return
      if (event.shiftKey && document.activeElement === items[0]) {event.preventDefault(); items[items.length - 1].focus()}
      else if (!event.shiftKey && document.activeElement === items[items.length - 1]) {event.preventDefault(); items[0].focus()}
    }
    document.addEventListener('keydown', onKey)
    return () => document.removeEventListener('keydown', onKey)
  })

  useEffect(() => {
    const onUnload = (event: BeforeUnloadEvent) => {if (dirty.current) {event.preventDefault(); event.returnValue = ''}}
    window.addEventListener('beforeunload', onUnload)
    return () => window.removeEventListener('beforeunload', onUnload)
  }, [])

  function requestClose() {
    if (locked.current) return
    if (dirty.current && !window.confirm('Закрыть форму? Несохранённые изменения будут потеряны.')) return
    dirty.current = false; onClose()
  }
  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (locked.current) return
    locked.current = true
    setPending(true)
    setErrors({})
    setSubmitError('')
    try {
      const response = await fetch(`${apiUrl}invitations/`, {
        method: 'POST', credentials: 'same-origin', headers: {'Content-Type': 'application/x-www-form-urlencoded',
          'X-CSRFToken': csrfToken, 'Accept': 'application/json'},
        body: new URLSearchParams({email, role}),
      })
      const result = await response.json()
      if (!response.ok) {
        setErrors(result.errors || {})
        setSubmitError(result.error || 'Проверьте данные формы.')
        return
      }
      dirty.current = false
      onSaved(result.message)
    } catch {
      setSubmitError('Ответ не получен. Проверьте приглашение или повторите отправку.')
    } finally {
      locked.current = false
      setPending(false)
    }
  }

  const fieldError = (name: string) => errors[name]?.length ? <small className="repair-intake-field-error" role="alert">{errors[name].join(' ')}</small> : null
  return createPortal(<div className="repair-intake-overlay" onMouseDown={event => {if (event.target === event.currentTarget) requestClose()}}>
    <div className="repair-finance-dialog repair-finance-entry-dialog repair-staff-dialog" ref={dialog} role="dialog" aria-modal="true" aria-labelledby="staff-dialog-title" tabIndex={-1}>
      <div className="repair-intake-modal-header"><div><span className="repair-panel-kicker">CRM РЕМОНТА ТЕХНИКИ · СОТРУДНИКИ</span><h2 id="staff-dialog-title">Пригласить сотрудника</h2></div>
        <button className="repair-intake-close" type="button" aria-label="Закрыть" onClick={requestClose}>×</button></div>
      <form className="repair-finance-form" onSubmit={submit}>
        <label>Email<input type="email" autoComplete="email" value={email} maxLength={254} required onChange={event => {
          setEmail(event.target.value); setErrors({}); setSubmitError(''); dirty.current = true
        }} disabled={pending}/>{fieldError('email')}</label>
        <label>Роль<select value={role} onChange={event => {setRole(event.target.value); dirty.current = true}} disabled={pending}>
          <option value="master">Мастер</option><option value="admin">Администратор</option>
        </select>{fieldError('role')}</label>
        <p className="repair-payroll-note">Укажите подтверждённый email сотрудника. Приглашение появится в разделе «CRM мастерской» его аккаунта.</p>
        {fieldError('__all__')}{submitError && <p className="repair-action-feedback is-error" role="alert">{submitError}</p>}
        <div className="repair-finance-footer"><button type="button" onClick={requestClose} disabled={pending}>Отмена</button><button type="submit" disabled={pending}>{pending ? 'Отправляем…' : 'Пригласить'}</button></div>
      </form>
    </div>
  </div>, document.body)
}

function StaffAccessModal({mode, member, apiUrl, csrfToken, onClose, onSaved}: {
  mode: 'role' | 'permissions' | 'percent' | 'access'; member: Member; apiUrl: string; csrfToken: string;
  onClose: () => void; onSaved: (message: string) => void
}) {
  const [role, setRole] = useState(member.role)
  const [percent, setPercent] = useState(member.percent || '0')
  const [enabled, setEnabled] = useState<string[]>(member.permissions?.filter(row => row.active).map(row => row.code) || [])
  const [pending, setPending] = useState(false)
  const [error, setError] = useState('')
  const dialog = useRef<HTMLDivElement>(null)
  const locked = useRef(false)
  const dirty = mode === 'role' ? role !== member.role : mode === 'percent' ? percent !== member.percent
    : mode === 'access' ? false : JSON.stringify(enabled.slice().sort()) !== JSON.stringify(
      member.permissions?.filter(row => row.active).map(row => row.code).sort() || [])
  const dirtyRef = useRef(false)
  dirtyRef.current = dirty

  useEffect(() => {
    const opener = document.activeElement instanceof HTMLElement ? document.activeElement : null
    const root = document.getElementById('root'); const wasInert = root?.inert ?? false
    const overflow = document.body.style.overflow
    if (root) root.inert = true
    document.body.style.overflow = 'hidden'
    dialog.current?.querySelector<HTMLButtonElement>('.repair-intake-close')?.focus()
    return () => {if (root) root.inert = wasInert; document.body.style.overflow = overflow; requestAnimationFrame(() => opener?.focus())}
  }, [])
  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      if (event.key === 'Escape') {event.preventDefault(); requestClose(); return}
      if (event.key !== 'Tab') return
      const items = [...(dialog.current?.querySelectorAll<HTMLElement>('button:not([disabled]), input:not([disabled]), select:not([disabled])') ?? [])].filter(item => item.getClientRects().length > 0)
      if (!items.length) return
      if (event.shiftKey && document.activeElement === items[0]) {event.preventDefault(); items[items.length - 1].focus()}
      else if (!event.shiftKey && document.activeElement === items[items.length - 1]) {event.preventDefault(); items[0].focus()}
    }
    document.addEventListener('keydown', onKey)
    return () => document.removeEventListener('keydown', onKey)
  })
  useEffect(() => {
    const onUnload = (event: BeforeUnloadEvent) => {if (dirtyRef.current) {event.preventDefault(); event.returnValue = ''}}
    window.addEventListener('beforeunload', onUnload)
    return () => window.removeEventListener('beforeunload', onUnload)
  }, [])
  function requestClose() {
    if (locked.current) return
    if (dirtyRef.current && !window.confirm('Закрыть форму? Несохранённые изменения будут потеряны.')) return
    onClose()
  }
  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (locked.current) return
    if (mode === 'access' && !window.confirm(member.status === 'approved'
      ? 'Деактивировать сотрудника? Доступ к мастерской будет закрыт.'
      : 'Активировать сотрудника? Доступ к мастерской будет восстановлен.')) return
    locked.current = true; setPending(true); setError('')
    const data = new URLSearchParams()
    if (mode === 'role') data.set('role', role)
    else if (mode === 'percent') data.set('percent', percent)
    else if (mode === 'access') data.set('active', member.status === 'approved' ? '0' : '1')
    else enabled.forEach(code => data.append('permissions', code))
    try {
      const endpoint = mode === 'permissions' ? 'permissions/update/' : `${mode}/`
      const response = await fetch(`${apiUrl}${member.id}/${endpoint}`, {
        method: 'POST', credentials: 'same-origin', headers: {'Content-Type': 'application/x-www-form-urlencoded',
          'X-CSRFToken': csrfToken, 'Accept': 'application/json'}, body: data.toString(),
      })
      const result = await response.json()
      if (!response.ok) {setError(result.error || Object.values(result.errors || {}).flat().join(' ') || 'Не удалось сохранить изменения.'); return}
      onSaved(mode === 'role' ? 'Роль обновлена.' : mode === 'permissions' ? 'Разрешения обновлены.'
        : mode === 'percent' ? 'Процент обновлён для будущих ремонтов.' : 'Доступ сотрудника обновлён.')
    } catch {setError('Не удалось получить ответ. Проверьте результат перед повтором.')}
    finally {locked.current = false; setPending(false)}
  }
  return createPortal(<div className="repair-intake-overlay" onMouseDown={event => {if (event.target === event.currentTarget) requestClose()}}>
    <div className="repair-finance-dialog repair-finance-entry-dialog repair-staff-dialog" ref={dialog} role="dialog" aria-modal="true" aria-labelledby="staff-access-title" tabIndex={-1}>
      <div className="repair-intake-modal-header"><div><span className="repair-panel-kicker">CRM РЕМОНТА ТЕХНИКИ · СОТРУДНИКИ</span>
        <h2 id="staff-access-title">{mode === 'role' ? 'Изменить роль' : mode === 'permissions' ? 'Права доступа'
          : mode === 'percent' ? 'Изменить процент' : member.status === 'approved' ? 'Деактивировать сотрудника' : 'Активировать сотрудника'}</h2><p>{member.name}</p></div>
        <button className="repair-intake-close" type="button" aria-label="Закрыть" onClick={requestClose}>×</button></div>
      <form className="repair-finance-form" onSubmit={submit}>
        {mode === 'role' ? <label>Роль<select value={role} onChange={event => setRole(event.target.value)} disabled={pending}>
          <option value="master">Мастер</option><option value="admin">Администратор</option>
        </select></label> : mode === 'percent' ? <label>Процент начисления<input type="number" min="0" max="100" step="0.01" required value={percent}
          onChange={event => setPercent(event.target.value)} disabled={pending}/></label> : mode === 'access' ?
          <p className="repair-payroll-note">{member.status === 'approved' ? 'Сотрудник потеряет доступ к мастерской. Исторические записи сохранятся.'
            : 'Сотрудник снова получит доступ согласно действующей роли и разрешениям.'}</p> : <div className="repair-staff-permissions">
          {(member.permissions || []).map(permission => <label key={permission.code}><input type="checkbox" checked={enabled.includes(permission.code)} disabled={pending}
            onChange={event => setEnabled(current => event.target.checked ? [...current, permission.code] : current.filter(code => code !== permission.code))}/>{permission.label}</label>)}
        </div>}
        {mode === 'role' && <p className="repair-payroll-note">При смене роли действующие индивидуальные разрешения будут отозваны.</p>}
        {error && <p role="alert" className="repair-action-feedback is-error">{error}</p>}
        <div className="repair-finance-footer"><button type="button" onClick={requestClose} disabled={pending}>Отмена</button><button type="submit" disabled={pending || (mode !== 'access' && !dirty)}>{pending ? 'Сохраняем…' : mode === 'access' ? member.status === 'approved' ? 'Деактивировать' : 'Активировать' : 'Сохранить'}</button></div>
      </form>
    </div>
  </div>, document.body)
}

export default function EmployeesPage({apiUrl, csrfToken, canManage}: {apiUrl: string; csrfToken: string; canManage: boolean}) {
  const [search, setSearch] = useState('')
  const [query, setQuery] = useState('')
  const [role, setRole] = useState('all')
  const [activity, setActivity] = useState('all')
  const [page, setPage] = useState(1)
  const [listing, setListing] = useState<Listing | null>(null)
  const [error, setError] = useState('')
  const [selected, setSelected] = useState<number | null>(null)
  const [detail, setDetail] = useState<Member | null>(null)
  const [detailError, setDetailError] = useState('')
  const [showModal, setShowModal] = useState(false)
  const [notice, setNotice] = useState('')
  const [revision, setRevision] = useState(0)
  const [accessMode, setAccessMode] = useState<'role' | 'permissions' | 'percent' | 'access' | null>(null)

  useEffect(() => {
    const controller = new AbortController()
    const url = new URL(apiUrl, window.location.origin)
    url.searchParams.set('q', query)
    url.searchParams.set('role', role)
    url.searchParams.set('activity', activity)
    url.searchParams.set('page', String(page))
    read<Listing>(url.toString(), controller.signal).then(data => {setListing(data); setError('')})
      .catch(reason => {if (!controller.signal.aborted) setError(reason.message)})
    return () => controller.abort()
  }, [apiUrl, query, role, activity, page, revision])

  useEffect(() => {
    if (selected === null) return
    const controller = new AbortController()
    const url = new URL(`${selected}/`, new URL(apiUrl, window.location.origin))
    read<{employee: Member}>(url.toString(), controller.signal).then(data => {setDetail(data.employee); setDetailError('')})
      .catch(reason => {if (!controller.signal.aborted) setDetailError(reason.message)})
    return () => controller.abort()
  }, [apiUrl, selected, revision])

  const filtered = Boolean(query || role !== 'all' || activity !== 'all')
  const resetFilters = () => {setSearch(''); setQuery(''); setRole('all'); setActivity('all'); setPage(1); setSelected(null); setDetail(null)}
  const openMember = (id: number) => {if (id === selected) return; setSelected(id); setDetail(null); setDetailError('')}

  return <div className="repair-payroll-page repair-employees-page">
    <WorkspaceHeader icon={Users} title="Сотрудники" description="Команда и права доступа">
      {canManage && <button className="staff-primary workspace-header-primary" type="button" onClick={() => {setShowModal(true); setNotice('')}}><Plus size={17} aria-hidden="true"/> Пригласить сотрудника</button>}
    </WorkspaceHeader>
    <section className="repair-panel repair-payroll-panel staff-list-panel" aria-label="Команда мастерской">
      <div className="staff-list-heading"><div><Users size={19}/><h2>{filtered ? 'Найдено сотрудников' : 'Команда'} {listing && <span>{listing.pagination.total}</span>}</h2></div></div>
      {notice && <p role="status" className="repair-action-feedback">{notice}</p>}
      <form className="repair-employee-search" onSubmit={event => {event.preventDefault(); setPage(1); setSelected(null); setDetail(null); setQuery(search.trim())}}>
        <label className="staff-search-field">Имя или email<span className="staff-search-input"><Search size={17} aria-hidden="true"/><input type="search" value={search} onChange={event => setSearch(event.target.value)} maxLength={120} placeholder="Найти сотрудника"/></span></label>
        <button type="submit">Найти</button>
        <label>Роль<select value={role} onChange={event => {setRole(event.target.value); setPage(1); setSelected(null); setDetail(null)}}>
          <option value="all">Все роли</option><option value="admin">Администратор</option><option value="master">Мастер</option>
        </select></label>
        <label>Активность<select value={activity} onChange={event => {setActivity(event.target.value); setPage(1); setSelected(null); setDetail(null)}}>
          <option value="all">Все</option><option value="active">Активные</option><option value="inactive">Неактивные</option>
        </select></label>
      </form>
      {filtered && <div className="staff-filter-info"><span>Показаны сотрудники по выбранным фильтрам</span><button type="button" onClick={resetFilters}>Сбросить фильтры</button></div>}
      {error && <p role="alert" className="repair-payroll-error">{error}</p>}
      {!listing && !error && <p role="status">Загружаем сотрудников…</p>}
      {listing && (listing.items.length ? <div className="repair-table-wrap"><table className="repair-data-table staff-table"><thead><tr><th>Сотрудник</th><th>Роль</th><th>Доступ</th><th>В команде с</th><th>Начисление</th><th>Разрешения</th></tr></thead><tbody>
        {listing.items.map(member => <tr key={member.id} className={selected === member.id ? 'is-selected' : ''}>
          <td data-label="Сотрудник"><button type="button" className="repair-employee-link staff-identity" aria-expanded={selected === member.id} onClick={() => openMember(member.id)}>
            <span className="staff-avatar" data-role={member.role} aria-hidden="true">{member.name.trim().split(/\s+/).slice(0, 2).map(word => Array.from(word)[0]).join('').toLocaleUpperCase('ru-RU')}</span>
            <span><strong>{member.name}</strong><small>{member.email}</small></span></button></td>
          <td data-label="Роль"><span className="staff-role" data-role={member.role}>{member.role === 'admin' ? <ShieldCheck size={14}/> : <Wrench size={14}/>} {member.role_label}</span></td>
          <td data-label="Доступ"><span className="staff-access" data-active={member.active}>{member.active ? 'Активен' : 'Неактивен'}</span><small>{member.status_label}</small></td>
          <td data-label="В команде с"><span className="staff-date">{date(member.joined_at)}</span></td>
          <td data-label="Начисление"><span className="staff-percent">{'percent' in member ? `${member.percent}%` : '—'}</span></td>
          <td data-label="Разрешения">{member.role === 'admin' ? <button className="staff-permission-link" type="button" onClick={() => openMember(member.id)}>Настроено · {member.active_permissions?.length || 0}</button> : <span className="staff-date">По роли</span>}</td>
        </tr>)}
      </tbody></table></div> : <div className="staff-empty"><span className="staff-empty-icon"><Users size={28}/></span><h3>{filtered ? 'Никого не нашли' : 'Соберите свою команду'}</h3>
        <p>{filtered ? 'Измените имя, роль или активность сотрудника.' : 'Добавьте мастеров и администраторов, чтобы назначать ремонты и управлять доступом.'}</p>
        {filtered ? <button type="button" className="staff-secondary" onClick={resetFilters}>Сбросить фильтры</button> : canManage && <button type="button" className="staff-secondary" onClick={() => setShowModal(true)}><Plus size={16}/> Пригласить сотрудника</button>}
      </div>)}
      {listing && listing.pagination.total_pages > 1 && <div className="repair-pagination repair-payroll-pagination">
        <button type="button" disabled={!listing.pagination.has_previous} onClick={() => {setPage(page - 1); setSelected(null); setDetail(null)}}>Назад</button>
        <span>{listing.pagination.page} / {listing.pagination.total_pages}</span>
        <button type="button" disabled={!listing.pagination.has_next} onClick={() => {setPage(page + 1); setSelected(null); setDetail(null)}}>Далее</button>
      </div>}
    </section>
    {selected !== null && <section className="repair-panel repair-payroll-panel staff-detail-panel" aria-label="Карточка сотрудника">
      <button className="staff-detail-close" type="button" aria-label="Закрыть карточку сотрудника" onClick={() => {setSelected(null); setDetail(null)}}><X size={18}/></button>
      {detailError && <p role="alert" className="repair-payroll-error">{detailError}</p>}
      {!detail && !detailError && <p role="status">Загружаем карточку…</p>}
      {detail && <><span className="staff-detail-kicker">ПРОФИЛЬ СОТРУДНИКА</span><h2>{detail.name}</h2><p className="repair-payroll-note">{detail.role_label} · {detail.status_label} · {detail.active ? 'активен' : 'неактивен'} · в команде с {date(detail.joined_at)}</p>
        {canManage && <div className="repair-staff-actions">
          {detail.status === 'approved' && detail.role !== 'owner' && <button type="button" onClick={() => setAccessMode('role')}>Изменить роль</button>}
          {detail.status === 'approved' && detail.role === 'admin' && <button type="button" onClick={() => setAccessMode('permissions')}>Права доступа</button>}
          {detail.active && detail.role === 'master' && 'percent' in detail && <button type="button" onClick={() => setAccessMode('percent')}>Изменить процент</button>}
          {(detail.status === 'approved' && detail.role !== 'owner' || detail.can_reactivate) && <button type="button" onClick={() => setAccessMode('access')}>
            {detail.status === 'approved' ? 'Деактивировать' : 'Активировать'}</button>}
        </div>}
        <div className="staff-detail-facts"><div><span>Email</span><strong>{detail.email || "—"}</strong></div>
        {'percent' in detail && <div><span>Процент будущих начислений</span><strong>{detail.percent}%</strong></div>}
        {detail.pay_interval_days && <div><span>График выплаты</span><strong>Каждые {detail.pay_interval_days} дней{detail.pay_schedule_start ? ` · с ${date(detail.pay_schedule_start)}` : ''}</strong></div>}</div>
        {detail.role === 'admin' && <div className="repair-payroll-distributions"><h3>Разрешения администратора</h3>
          {detail.permissions?.length ? <ul>{detail.permissions.map(permission => <li key={permission.code}><span>{permission.label}</span><strong>{permission.active ? 'Разрешено' : 'Нет доступа'}</strong></li>)}</ul> : <p>Разрешений нет.</p>}</div>}
        {detail.role === 'master' && <p className="repair-payroll-note">Доступ мастера определяется ролью и подтверждённым членством в мастерской.</p>}
      </>}
    </section>}
    {showModal && <StaffModal apiUrl={apiUrl} csrfToken={csrfToken} onClose={() => setShowModal(false)} onSaved={message => {
      setShowModal(false); setNotice(message); setPage(1); setQuery(''); setSearch(''); setRole('all'); setActivity('all'); setRevision(value => value + 1)
    }}/>}
    {accessMode && detail && <StaffAccessModal mode={accessMode} member={detail} apiUrl={apiUrl} csrfToken={csrfToken}
      onClose={() => setAccessMode(null)} onSaved={message => {setAccessMode(null); setNotice(message); setDetail(null); setRevision(value => value + 1)}}/>}
  </div>
}
