import {useEffect, useState, type FormEvent} from 'react'

type Status = {id: string; name: string; system_state: string; color: string; display_order: number; is_active: boolean; is_system: boolean}
type Transition = {id: number; from_id: string; to_id: string; is_active: boolean}
type Catalog = {statuses: Status[]; transitions: Transition[]; editable: boolean; editor_schema_ready: boolean; graph_revision: string}
type StatusDraft = {name: string; system_state: string; color: string; display_order: string; is_active: boolean}
type Modal = {kind: 'status' | 'transition'; item: Status | null; draft: StatusDraft; fromId: string; toId: string;
  token: string; retryBody: string | null; initial: string}

const systems: Record<string, string> = {accepted: 'Принято', diagnostic: 'Диагностика', approval: 'Согласование',
  waiting_part: 'Ожидает деталь', repair: 'Ремонт', ready: 'Готово', issued: 'Выдано', canceled: 'Отменено'}
const intermediate = ['accepted', 'diagnostic', 'approval', 'waiting_part', 'repair']
const emptyDraft = (): StatusDraft => ({name: '', system_state: 'diagnostic', color: '#64748B', display_order: '0', is_active: true})

export default function RepairStatusesTab({apiUrl, csrfToken, onDirty}: {
  apiUrl: string; csrfToken: string; onDirty: (dirty: boolean) => void
}) {
  const [catalog, setCatalog] = useState<Catalog | null>(null)
  const [modal, setModal] = useState<Modal | null>(null)
  const [pending, setPending] = useState(false)
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')
  const [query, setQuery] = useState('')
  const modalDirty = !!modal && (modal.retryBody !== null || JSON.stringify([modal.draft, modal.fromId, modal.toId]) !== modal.initial)

  useEffect(() => {
    const controller = new AbortController()
    fetch(apiUrl, {credentials: 'same-origin', signal: controller.signal, headers: {Accept: 'application/json'}})
      .then(async response => {if (!response.ok) throw new Error('Не удалось загрузить статусы.'); return response.json() as Promise<Catalog>})
      .then(setCatalog).catch(reason => {if (!controller.signal.aborted) setError(reason.message)})
    return () => controller.abort()
  }, [apiUrl])
  useEffect(() => {onDirty(modalDirty); return () => onDirty(false)}, [modalDirty, onDirty])

  async function refresh() {
    const response = await fetch(apiUrl, {credentials: 'same-origin', headers: {Accept: 'application/json'}})
    if (!response.ok) throw new Error('Не удалось обновить статусы.')
    setCatalog(await response.json() as Catalog)
  }

  async function token(kind: 'status' | 'transition') {
    const response = await fetch(`${apiUrl}create-token/${kind}/`, {credentials: 'same-origin'})
    if (!response.ok) throw new Error('Не удалось подготовить форму.')
    return (await response.json() as {token: string}).token
  }

  async function openStatus(item: Status | null = null) {
    setError(''); setNotice('')
    try {
      const draft: StatusDraft = item ? {name: item.name, system_state: item.system_state, color: item.color,
        display_order: String(item.display_order), is_active: item.is_active} : emptyDraft()
      setModal({kind: 'status', item, draft, fromId: '', toId: '', token: item ? '' : await token('status'),
        retryBody: null, initial: JSON.stringify([draft, '', ''])})
    } catch (reason) {setError(reason instanceof Error ? reason.message : 'Не удалось открыть форму.')}
  }

  async function openTransition() {
    setError(''); setNotice('')
    try {
      const draft = emptyDraft()
      setModal({kind: 'transition', item: null, draft, fromId: '', toId: '', token: await token('transition'),
        retryBody: null, initial: JSON.stringify([draft, '', ''])})
    } catch (reason) {setError(reason instanceof Error ? reason.message : 'Не удалось открыть форму.')}
  }

  function closeModal() {
    if (pending) return
    if (modalDirty && !window.confirm('Несохранённые изменения будут потеряны. Закрыть форму?')) return
    setModal(null); setError('')
  }

  async function post(url: string, body: string) {
    const response = await fetch(url, {method: 'POST', credentials: 'same-origin',
      headers: {'Content-Type': 'application/x-www-form-urlencoded', 'X-CSRFToken': csrfToken, Accept: 'application/json'}, body})
    const data = await response.json().catch(() => ({})) as {error?: string; errors?: Record<string, string[]>}
    if (!response.ok) throw new Error(data.error || Object.values(data.errors || {}).flat().join(' ') || 'Не удалось сохранить изменение.')
  }

  async function save(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (!modal || !catalog || pending) return
    setPending(true); setError(''); setNotice('')
    const body = modal.retryBody || new URLSearchParams(modal.kind === 'transition' ? {
      from_status: modal.fromId, to_status: modal.toId, token: modal.token, graph_revision: catalog.graph_revision,
    } : modal.item ? {
      name: modal.draft.name, color: modal.draft.color, display_order: modal.draft.display_order,
      is_active: modal.draft.is_active ? '1' : '0', graph_revision: catalog.graph_revision,
    } : {
      name: modal.draft.name, system_state: modal.draft.system_state, color: modal.draft.color,
      display_order: modal.draft.display_order, token: modal.token, graph_revision: catalog.graph_revision,
    }).toString()
    const url = modal.kind === 'transition' ? `${apiUrl}transitions/create/` :
      modal.item ? `${apiUrl}${modal.item.id}/update/` : `${apiUrl}create/`
    try {
      await post(url, body)
      await refresh()
      setModal(null); setNotice('Настройки статусов сохранены.')
    } catch (reason) {
      if (reason instanceof TypeError) setModal(current => current ? {...current, retryBody: body} : current)
      setError(reason instanceof Error ? reason.message : 'Ответ не получен. Повторите запрос с тем же ключом.')
    } finally {setPending(false)}
  }

  async function toggleTransition(edge: Transition) {
    if (!catalog || pending || !window.confirm(edge.is_active ? 'Отключить переход?' : 'Включить переход?')) return
    setPending(true); setError(''); setNotice('')
    try {
      await post(`${apiUrl}transitions/${edge.id}/active/`, new URLSearchParams({
        is_active: edge.is_active ? '0' : '1', graph_revision: catalog.graph_revision,
      }).toString())
      await refresh(); setNotice(edge.is_active ? 'Переход отключён.' : 'Переход включён.')
    } catch (reason) {setError(reason instanceof Error ? reason.message : 'Не удалось изменить переход.')}
    finally {setPending(false)}
  }

  const statuses = catalog?.statuses.filter(row => row.name.toLocaleLowerCase().includes(query.trim().toLocaleLowerCase())) || []
  const byId = new Map(catalog?.statuses.map(row => [row.id, row]) || [])
  const available = catalog?.statuses.filter(row => row.is_active) || []

  return <section className="repair-panel repair-workflow-editor">
    <div className="repair-device-catalog-head"><div><h2>Этапы ремонта</h2>
      <p className="repair-payroll-note">Эти названия и цвета видны в списке заказов и в карточке ремонта.</p></div>
      {catalog?.editable && <button type="button" className="repair-device-catalog-primary" onClick={() => void openStatus()}>Добавить статус</button>}</div>
    {!catalog ? <p role="status">{error || 'Загружаем статусы…'}</p> : <>
      {!catalog.editor_schema_ready && <p role="status" className="repair-payroll-note">Редактор будет доступен после применения миграции схемы.</p>}
      <label className="repair-workflow-search">Поиск статуса<input type="search" value={query} onChange={event => setQuery(event.target.value)} placeholder="Название"/></label>
      <div className="repair-device-catalog-table-wrap"><table className="repair-device-catalog-table"><thead><tr><th>Название</th><th>Этап</th><th>Порядок</th><th>Активность</th><th>Действие</th></tr></thead><tbody>
        {statuses.map(row => <tr key={row.id}><td><span className="repair-workflow-color" style={{backgroundColor: row.color}}/><strong>{row.name}</strong>{row.is_system && <small className="settings-system-tag">Системный</small>}</td>
          <td data-caption="Этап">{systems[row.system_state]}</td><td data-caption="Порядок">{row.display_order}</td><td><span className="settings-state" data-active={row.is_active}>{row.is_active ? 'Активен' : 'Отключён'}</span></td>
          <td>{catalog.editable && <button type="button" onClick={() => void openStatus(row)}>Изменить</button>}</td></tr>)}
        {!statuses.length && <tr><td colSpan={5}>Статусы не найдены.</td></tr>}
      </tbody></table></div>
      <div className="repair-workflow-transitions-head"><h3>Разрешённые переходы</h3>{catalog.editable && <button type="button" onClick={() => void openTransition()}>Добавить переход</button>}</div>
      <div className="repair-workflow-transition-list">{catalog.transitions.map(edge => <div key={edge.id} className="repair-workflow-transition">
        <span className="settings-transition-path">
          <i aria-hidden="true" style={{backgroundColor: byId.get(edge.from_id)?.color}}/>{byId.get(edge.from_id)?.name || 'Неизвестный статус'}
          <b>→</b><i aria-hidden="true" style={{backgroundColor: byId.get(edge.to_id)?.color}}/>{byId.get(edge.to_id)?.name || 'Неизвестный статус'}
        </span>
        <span className="settings-state" data-active={edge.is_active}>{edge.is_active ? 'Разрешён' : 'Отключён'}</span>
        {catalog.editable && <button type="button" disabled={pending} onClick={() => void toggleTransition(edge)}>{edge.is_active ? 'Отключить' : 'Включить'}</button>}
      </div>)}{!catalog.transitions.length && <p className="repair-payroll-note">Переходов нет.</p>}</div>
    </>}
    {error && <p role="alert" className="repair-action-feedback is-error">{error}</p>}
    {notice && <p role="status" className="repair-action-feedback">{notice}</p>}
    {modal && catalog && <div className="repair-intake-overlay" onMouseDown={event => {if (event.target === event.currentTarget) closeModal()}}>
      <div className="repair-intake-dialog repair-device-catalog-dialog" role="dialog" aria-modal="true" aria-label={modal.kind === 'transition' ? 'Настроить переход' : modal.item ? 'Изменить статус' : 'Добавить статус'}>
        <div className="repair-intake-modal-header"><div><span className="repair-eyebrow">НАСТРОЙКИ</span><h2>{modal.kind === 'transition' ? 'Добавить переход' : modal.item ? 'Изменить статус' : 'Добавить статус'}</h2></div>
          <button type="button" className="repair-intake-close" aria-label="Закрыть" onClick={closeModal} disabled={pending}>×</button></div>
        <form onSubmit={save} className="repair-device-catalog-modal-form">
          {modal.kind === 'transition' ? <>
            <label>Из статуса<select required value={modal.fromId} disabled={!!modal.retryBody} onChange={event => setModal({...modal, fromId: event.target.value})}><option value="">Выберите</option>{available.map(row => <option key={row.id} value={row.id}>{row.name}</option>)}</select></label>
            <label>В статус<select required value={modal.toId} disabled={!!modal.retryBody} onChange={event => setModal({...modal, toId: event.target.value})}><option value="">Выберите</option>{available.filter(row => row.id !== modal.fromId).map(row => <option key={row.id} value={row.id}>{row.name}</option>)}</select></label>
            <p className="repair-payroll-note">Между системными этапами действуют только разрешённые правила ремонта. Выдача оформляется отдельным действием.</p>
          </> : <>
            <label>Название<input required maxLength={80} value={modal.draft.name} disabled={!!modal.retryBody} onChange={event => setModal({...modal, draft: {...modal.draft, name: event.target.value}})}/></label>
            {modal.item ? <p className="repair-payroll-note">Системный этап: {systems[modal.item.system_state]}. Его код нельзя изменить.</p> :
              <label>Системный этап<select value={modal.draft.system_state} disabled={!!modal.retryBody} onChange={event => setModal({...modal, draft: {...modal.draft, system_state: event.target.value}})}>{intermediate.map(code => <option key={code} value={code}>{systems[code]}</option>)}</select></label>}
            <label>Цвет<input type="color" value={modal.draft.color} disabled={!!modal.retryBody} onChange={event => setModal({...modal, draft: {...modal.draft, color: event.target.value}})}/></label>
            <label>Порядок<input type="number" min={0} max={1000000} value={modal.draft.display_order} disabled={!!modal.retryBody} onChange={event => setModal({...modal, draft: {...modal.draft, display_order: event.target.value}})}/></label>
            {modal.item && !modal.item.is_system && <label className="repair-device-catalog-check"><input type="checkbox" checked={modal.draft.is_active} disabled={!!modal.retryBody} onChange={event => setModal({...modal, draft: {...modal.draft, is_active: event.target.checked}})}/>Активен</label>}
          </>}
          {error && <p role="alert" className="repair-action-feedback is-error">{error}</p>}
          <div className="repair-device-catalog-modal-actions"><button type="button" onClick={closeModal} disabled={pending}>Отмена</button>
            <button type="submit" disabled={pending || (!!modal.item && !modalDirty)}>{pending ? 'Сохраняем…' : modal.retryBody ? 'Повторить отправку' : 'Сохранить'}</button></div>
        </form>
      </div></div>}
  </section>
}
