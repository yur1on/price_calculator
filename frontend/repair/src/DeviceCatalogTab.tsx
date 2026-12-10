import {useEffect, useState, type FormEvent} from 'react'
import PageHelp from './PageHelp'

type Kind = 'device-types' | 'brands' | 'models' | 'issues'
type Row = {id: number; name: string; is_active: boolean; sort_order: number; brand_id?: number; brand_name?: string; text?: string}
type Catalog = {device_types: Row[]; brands: Row[]; models: Row[]; issues: Row[]}
type Draft = {name: string; sort_order: string; is_active: boolean; brand: string; text: string}
type Modal = {kind: Kind; item: Row | null; token: string; initial: Draft; draft: Draft; retryBody: string | null}

const kinds: {kind: Kind; label: string; singular: string; field: keyof Catalog}[] = [
  {kind: 'device-types', label: 'Типы устройств', singular: 'тип устройства', field: 'device_types'},
  {kind: 'brands', label: 'Бренды', singular: 'бренд', field: 'brands'},
  {kind: 'models', label: 'Модели', singular: 'модель', field: 'models'},
  {kind: 'issues', label: 'Неисправности', singular: 'неисправность', field: 'issues'},
]
const emptyDraft = (): Draft => ({name: '', sort_order: '0', is_active: true, brand: '', text: ''})

export default function DeviceCatalogTab({apiUrl, csrfToken, onDirty}: {
  apiUrl: string; csrfToken: string; onDirty: (dirty: boolean) => void
}) {
  const [catalog, setCatalog] = useState<Catalog | null>(null)
  const [kind, setKind] = useState<Kind>('device-types')
  const [query, setQuery] = useState('')
  const [brandFilter, setBrandFilter] = useState('')
  const [modal, setModal] = useState<Modal | null>(null)
  const [pending, setPending] = useState(false)
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')
  const [errors, setErrors] = useState<Record<string, string[]>>({})
  const modalDirty = !!modal && (modal.retryBody !== null || JSON.stringify(modal.draft) !== JSON.stringify(modal.initial))
  const selected = kinds.find(item => item.kind === kind)!

  useEffect(() => {
    const controller = new AbortController()
    fetch(apiUrl, {credentials: 'same-origin', signal: controller.signal, headers: {'Accept': 'application/json'}})
      .then(async response => {if (!response.ok) throw new Error('Не удалось загрузить справочники.'); return response.json() as Promise<Catalog>})
      .then(setCatalog)
      .catch(reason => {if (!controller.signal.aborted) setError(reason.message)})
    return () => controller.abort()
  }, [apiUrl])
  useEffect(() => {onDirty(modalDirty); return () => onDirty(false)}, [modalDirty, onDirty])

  async function refresh() {
    const response = await fetch(apiUrl, {credentials: 'same-origin', headers: {'Accept': 'application/json'}})
    if (!response.ok) throw new Error('Не удалось обновить справочники.')
    setCatalog(await response.json() as Catalog)
  }

  async function openModal(item: Row | null = null) {
    setError(''); setErrors({}); setNotice('')
    let token = ''
    if (!item && kind !== 'issues') {
      try {
        const response = await fetch(`${apiUrl}${kind}/token/`, {credentials: 'same-origin'})
        if (!response.ok) throw new Error('Не удалось подготовить форму.')
        token = (await response.json()).token
      } catch {setError('Не удалось подготовить форму. Повторите попытку.'); return}
    }
    const draft: Draft = item ? {name: item.name, sort_order: String(item.sort_order),
      is_active: item.is_active, brand: item.brand_id ? String(item.brand_id) : '', text: item.text || ''} : emptyDraft()
    setModal({kind, item, token, initial: draft, draft, retryBody: null})
  }

  function closeModal() {
    if (pending) return
    if (modalDirty && !window.confirm('Несохранённые изменения будут потеряны. Закрыть форму?')) return
    setModal(null); setErrors({}); setError('')
  }

  async function save(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (!modal || pending) return
    setPending(true); setError(''); setErrors({})
    const body = modal.retryBody || new URLSearchParams({
      name: modal.draft.name, sort_order: modal.draft.sort_order,
      ...(modal.draft.is_active ? {is_active: 'on'} : {}),
      ...(modal.kind === 'models' ? {brand: modal.draft.brand} : {}),
      ...(modal.kind === 'issues' ? {text: modal.draft.text} : {}),
      ...(!modal.item && modal.kind !== 'issues' ? {token: modal.token} : {}),
    }).toString()
    try {
      const url = modal.item ? `${apiUrl}${modal.kind}/${modal.item.id}/` : `${apiUrl}${modal.kind}/`
      const response = await fetch(url, {method: 'POST', credentials: 'same-origin',
        headers: {'Content-Type': 'application/x-www-form-urlencoded', 'X-CSRFToken': csrfToken, 'Accept': 'application/json'}, body})
      const result = await response.json()
      if (!response.ok) {setErrors(result.errors || {}); setError(result.error || 'Проверьте поля формы.'); return}
      await refresh()
      setModal(null); setNotice(modal.item ? 'Запись обновлена.' : 'Запись добавлена.')
    } catch {
      setModal(current => current ? {...current, retryBody: body} : current)
      setError('Ответ не получен. Повторите отправку с теми же данными или закройте форму.')
    } finally {setPending(false)}
  }

  async function setActive(item: Row) {
    if (pending) return
    setPending(true); setError(''); setNotice('')
    try {
      const response = await fetch(`${apiUrl}${kind}/${item.id}/active/`, {method: 'POST', credentials: 'same-origin',
        headers: {'Content-Type': 'application/x-www-form-urlencoded', 'X-CSRFToken': csrfToken, 'Accept': 'application/json'},
        body: new URLSearchParams({is_active: item.is_active ? '0' : '1'})})
      if (!response.ok) throw new Error('Не удалось изменить активность.')
      await refresh(); setNotice(item.is_active ? 'Запись деактивирована.' : 'Запись активирована.')
    } catch {setError('Не удалось изменить активность. Проверьте состояние и повторите действие.')}
    finally {setPending(false)}
  }

  const rows = catalog ? catalog[selected.field].filter(item => (
    item.name.toLocaleLowerCase().includes(query.trim().toLocaleLowerCase())
    && (kind !== 'models' || !brandFilter || String(item.brand_id) === brandFilter)
  )) : []
  return <section className="repair-panel repair-device-catalog">
    <div className="repair-device-catalog-head"><div><h2>Справочники приёмки</h2>
      <p className="repair-payroll-note">Техника и шаблоны неисправностей вашей мастерской. Бренды общие для всех типов устройств.</p></div>
      <button type="button" className="repair-device-catalog-primary" onClick={() => void openModal()} disabled={!catalog}>Добавить {selected.singular}</button></div>
    <PageHelp topic="device-catalog">
      <p><strong>Начните с готовых типов устройств.</strong> В стартовый список входят телефон, планшет, ноутбук, смарт-часы и телевизор. Например, для ноутбука добавьте бренд Lenovo, а затем модель ThinkPad T14 и укажите для неё этот бренд.</p>
      <p>При приёмке выберите тип и бренд — CRM предложит модели этого бренда. Редкую модель можно вписать вручную прямо в заказе.</p>
      <p><strong>Сохраните частые неисправности.</strong> Например, добавьте «Не включается». При приёмке этот вариант появится в поле «Шаблон неисправности».</p>
    </PageHelp>
    <div className="repair-device-catalog-tabs" role="tablist" aria-label="Справочник">
      {kinds.map(item => <button key={item.kind} type="button" role="tab" aria-selected={kind === item.kind}
        onClick={() => {setKind(item.kind); setQuery(''); setBrandFilter('')}}>{item.label}{catalog && <span className="settings-tab-count">{catalog[item.field].length}</span>}</button>)}
    </div>
    <div className="repair-device-catalog-filters"><label>Поиск<input type="search" value={query} onChange={event => setQuery(event.target.value)} placeholder="Название"/></label>
      {kind === 'models' && <label>Бренд<select value={brandFilter} onChange={event => setBrandFilter(event.target.value)}>
        <option value="">Все бренды</option>{catalog?.brands.map(brand => <option key={brand.id} value={brand.id}>{brand.name}</option>)}
      </select></label>}</div>
    {!catalog ? <p role="status">{error || 'Загружаем справочники…'}</p> : rows.length ?
      <div className="repair-device-catalog-table-wrap"><table className="repair-device-catalog-table"><thead><tr><th>Название</th>{kind === 'models' && <th>Бренд</th>}<th>Состояние</th><th>Действия</th></tr></thead><tbody>
        {rows.map(item => <tr key={item.id}><td><strong>{item.name}</strong>{kind === 'issues' && <p className="settings-issue-description">{item.text}</p>}</td>{kind === 'models' && <td data-caption="Бренд">{item.brand_name}</td>}
          <td><span className="settings-state" data-active={item.is_active}>{item.is_active ? 'Активен' : 'Неактивен'}</span></td><td><div className="repair-device-catalog-actions">
            <button type="button" onClick={() => void openModal(item)} disabled={kind === 'models' && !catalog.brands.some(brand => brand.id === item.brand_id && brand.is_active)}>Изменить</button>
            <button type="button" disabled={pending} onClick={() => void setActive(item)}>{item.is_active ? 'Деактивировать' : 'Активировать'}</button>
          </div></td></tr>)}</tbody></table></div> : <div className="settings-catalog-empty">
        <strong>{query.trim() || brandFilter ? 'Совпадений нет' : 'Справочник пока пуст'}</strong>
        <p>{query.trim() || brandFilter ? 'Попробуйте изменить параметры поиска.' : 'Добавьте первую запись, чтобы использовать её при приёмке ремонта.'}</p>
      </div>}
    {error && <p role="alert" className="repair-action-feedback is-error">{error}</p>}
    {notice && <p role="status" className="repair-action-feedback">{notice}</p>}
    {modal && <div className="repair-intake-overlay" onMouseDown={event => {if (event.target === event.currentTarget) closeModal()}}>
      <div className="repair-intake-dialog repair-device-catalog-dialog" role="dialog" aria-modal="true" aria-label={modal.item ? 'Изменить запись справочника' : 'Добавить запись справочника'}>
        <div className="repair-intake-modal-header"><div><span className="repair-eyebrow">{selected.label.toUpperCase()}</span><h2>{modal.item ? 'Изменить' : 'Добавить'} {selected.singular}</h2></div>
          <button type="button" className="repair-intake-close" aria-label="Закрыть" onClick={closeModal} disabled={pending}>×</button></div>
        <form onSubmit={save} className="repair-device-catalog-modal-form">
          <label>Название<input required maxLength={modal.kind === 'issues' ? 180 : modal.kind === 'models' ? 140 : 100} value={modal.draft.name}
            disabled={!!modal.retryBody} onChange={event => setModal({...modal, draft: {...modal.draft, name: event.target.value}})}/>{errors.name?.map(message => <small role="alert" key={message}>{message}</small>)}</label>
          {modal.kind === 'models' && <label>Бренд<select required value={modal.draft.brand} disabled={!!modal.retryBody} onChange={event => setModal({...modal, draft: {...modal.draft, brand: event.target.value}})}>
            <option value="">Выберите бренд</option>{catalog?.brands.filter(brand => brand.is_active).map(brand => <option key={brand.id} value={brand.id}>{brand.name}</option>)}
          </select>{errors.brand?.map(message => <small role="alert" key={message}>{message}</small>)}</label>}
          {modal.kind === 'issues' && <label>Описание неисправности<textarea required rows={3} value={modal.draft.text} disabled={!!modal.retryBody} onChange={event => setModal({...modal, draft: {...modal.draft, text: event.target.value}})}/>{errors.text?.map(message => <small role="alert" key={message}>{message}</small>)}</label>}
          <label>Порядок<input type="number" min={0} value={modal.draft.sort_order} disabled={!!modal.retryBody}
            onChange={event => setModal({...modal, draft: {...modal.draft, sort_order: event.target.value}})}/>{errors.sort_order?.map(message => <small role="alert" key={message}>{message}</small>)}</label>
          <label className="repair-device-catalog-check"><input type="checkbox" checked={modal.draft.is_active} disabled={!!modal.retryBody}
            onChange={event => setModal({...modal, draft: {...modal.draft, is_active: event.target.checked}})}/>Активен</label>
          {errors.__all__?.map(message => <p role="alert" key={message} className="repair-action-feedback is-error">{message}</p>)}
          {error && <p role="alert" className="repair-action-feedback is-error">{error}</p>}
          <div className="repair-device-catalog-modal-actions"><button type="button" onClick={closeModal} disabled={pending}>Отмена</button>
            <button type="submit" disabled={pending}>{pending ? 'Сохраняем…' : modal.retryBody ? 'Повторить отправку' : 'Сохранить'}</button></div>
        </form>
      </div></div>}
  </section>
}
