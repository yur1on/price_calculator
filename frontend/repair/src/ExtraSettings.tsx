import {useEffect, useRef, useState} from 'react'
import {ImagePlus, BellRing, Clock3} from 'lucide-react'

const headers = (csrfToken: string) => ({'X-CSRFToken': csrfToken, Accept: 'application/json'})
const message = (data: {error?: string; errors?: Record<string, string[]>}) => data.error || Object.values(data.errors || {}).flat().join(' ') || 'Не удалось сохранить изменения.'

export function LogoSettings({apiUrl, csrfToken, url, onSaved, onDirty}: {
  apiUrl: string; csrfToken: string; url: string | null; onSaved: (url: string | null) => void; onDirty: (dirty: boolean) => void
}) {
  const [file, setFile] = useState<File | null>(null)
  const [preview, setPreview] = useState('')
  const [pending, setPending] = useState(false)
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')
  const input = useRef<HTMLInputElement>(null)
  const busy = useRef(false)
  useEffect(() => {onDirty(!!file || pending); return () => onDirty(false)}, [file, pending, onDirty])
  useEffect(() => {if (!file) {setPreview(''); return}; const objectUrl = URL.createObjectURL(file); setPreview(objectUrl); return () => URL.revokeObjectURL(objectUrl)}, [file])
  async function save(action: 'upload' | 'remove') {
    if (busy.current || (action === 'upload' && !file)) return
    if (action === 'remove' && !window.confirm('Удалить логотип мастерской?')) return
    busy.current = true; setPending(true); setError(''); setNotice('')
    const body = new FormData(); body.set('action', action)
    if (action === 'upload' && file) body.set('logo', file)
    try {
      const response = await fetch(apiUrl, {method: 'POST', credentials: 'same-origin', headers: headers(csrfToken), body})
      const result = await response.json()
      if (!response.ok) throw new Error(message(result))
      onSaved(result.logo_url); setFile(null); if (input.current) input.current.value = ''
      setNotice(action === 'remove' ? 'Логотип удалён.' : 'Логотип сохранён.')
    } catch (reason) {setError(reason instanceof Error ? reason.message : 'Ответ не получен. Можно повторить отправку.')}
    finally {busy.current = false; setPending(false)}
  }
  return <div className="settings-logo">
    <div className="settings-logo-preview">{preview || url ? <img src={preview || url!} alt="Логотип мастерской"/> : <ImagePlus size={28}/>}</div>
    <div><strong>Логотип мастерской</strong><p>Для мастерской и печатных документов. Изображение до 2 МБ.</p>
      <label className="settings-file-label">Выбрать изображение<input ref={input} type="file" accept="image/png,image/jpeg,image/webp,image/gif" disabled={pending} onChange={e => {setFile(e.target.files?.[0] || null); setError(''); setNotice('')}}/></label>
      {file && <small>{file.name}</small>}
      <div className="settings-extra-actions">
        {file && <><button type="button" disabled={pending} onClick={() => void save('upload')}>{pending ? 'Сохраняем…' : 'Сохранить логотип'}</button><button type="button" disabled={pending} onClick={() => {setFile(null); if (input.current) input.current.value = ''}}>Отменить выбор</button></>}
        {url && !file && <button type="button" disabled={pending} onClick={() => void save('remove')}>Удалить логотип</button>}
      </div>
      {error && <p role="alert" className="repair-action-feedback is-error">{error}</p>}
      {notice && <p role="status">{notice}</p>}
    </div>
  </div>
}

const warningFields = [
  {key: 'diagnostic_warning_hours', label: 'Диагностика', unit: 'часов', hint: 'Без изменений на этапе диагностики'},
  {key: 'approval_warning_hours', label: 'Согласование', unit: 'часов', hint: 'Без изменений на этапе согласования'},
  {key: 'waiting_part_warning_days', label: 'Ожидание детали', unit: 'дней', hint: 'Ремонт ожидает запчасть'},
  {key: 'ready_warning_days', label: 'Ожидание выдачи', unit: 'дней', hint: 'Ремонт готов, но ещё не выдан'},
]
export function WarningSettings({apiUrl, csrfToken, onDirty}: {apiUrl: string; csrfToken: string; onDirty: (dirty: boolean) => void}) {
  const [original, setOriginal] = useState<Record<string, string> | null>(null)
  const [values, setValues] = useState<Record<string, string>>({})
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')
  const [pending, setPending] = useState(false)
  const busy = useRef(false)
  const dirty = !!original && JSON.stringify(original) !== JSON.stringify(values)
  function loaded(data: {values: Record<string, number>}) {const next = Object.fromEntries(Object.entries(data.values).map(([k,v]) => [k,String(v)])); setOriginal(next); setValues(next)}
  useEffect(() => {
    const controller = new AbortController()
    fetch(apiUrl, {credentials: 'same-origin', signal: controller.signal}).then(async r => {if (!r.ok) throw Error('Не удалось загрузить сроки.'); loaded(await r.json())}).catch(e => {if (!controller.signal.aborted) setError(e.message)})
    return () => controller.abort()
  }, [apiUrl])
  useEffect(() => {onDirty(dirty || pending); return () => onDirty(false)}, [dirty, pending, onDirty])
  return <form className="repair-panel settings-warning-form" onSubmit={async e => {
    e.preventDefault(); if (busy.current) return
    busy.current = true; setPending(true); setError(''); setNotice('')
    try {
      const r = await fetch(apiUrl, {method: 'POST', credentials: 'same-origin', headers: {...headers(csrfToken), 'Content-Type': 'application/x-www-form-urlencoded'}, body: new URLSearchParams(values)})
      const result = await r.json(); if (!r.ok) throw Error(message(result))
      loaded(result); setNotice('Сроки предупреждений сохранены.')
    } catch (e) {setError(e instanceof Error ? e.message : 'Не удалось сохранить сроки.')}
    finally {busy.current = false; setPending(false)}
  }}>
    <div className="settings-profile-title"><span className="settings-section-icon"><BellRing size={21}/></span><div><h2>Сроки и предупреждения</h2><p>Когда ремонт без изменений требует внимания</p></div></div>
    <p className="repair-payroll-note">Эти сроки используются действующей аналитикой для предупреждений. Они не меняют статус ремонта и не отправляют клиенту сообщения.</p>
    {!original && !error && <p role="status">Загружаем сроки…</p>}
    <fieldset disabled={pending || !original} className="settings-warning-grid">
      {warningFields.map(field => <label key={field.key}><span><Clock3 size={16}/>{field.label}</span><small>{field.hint}</small><div><input aria-label={field.label} type="number" min={1} max={3650} required value={values[field.key] || ''} onChange={e => setValues({...values, [field.key]: e.target.value})}/><span>{field.unit}</span></div></label>)}
    </fieldset>
    {error && <p role="alert" className="repair-action-feedback is-error">{error}</p>}
    {notice && <p role="status" className="repair-action-feedback">{notice}</p>}
    <div className="repair-settings-actions">{dirty && <span>Есть несохранённые изменения</span>}<button type="submit" disabled={!dirty || pending}>{pending ? 'Сохраняем…' : 'Сохранить сроки'}</button></div>
  </form>
}
