import {useEffect, useRef, useState, type FormEvent} from 'react'

type Documents = {workshop_name: string; address: string; phone: string; email: string; website: string;
  receipt_terms: string; act_terms: string; warranty_terms: string}
type Term = {id: number; days: number; label: string; sort_order: number; is_default: boolean; is_active: boolean}
type Preview = {id: number; number: string; device: string; receipt_url: string; act_url: string; warranty_url: string}
type Payload = {documents: Documents; configured: boolean; warranty_terms: Term[]; preview_orders: Preview[]}
type TermDraft = {days: string; label: string; sort_order: string; is_default: boolean; is_active: boolean}

const blankTerm = (): TermDraft => ({days: '', label: '', sort_order: '0', is_default: false, is_active: true})
const documentFields: {key: keyof Documents; label: string; long?: boolean; max?: number}[] = [
  {key: 'workshop_name', label: 'Название в документах', max: 160},
  {key: 'address', label: 'Адрес в документах', max: 255},
  {key: 'phone', label: 'Телефон в документах', max: 80},
  {key: 'email', label: 'Email', max: 254},
  {key: 'website', label: 'Сайт', max: 255},
  {key: 'receipt_terms', label: 'Условия приёма', long: true},
  {key: 'act_terms', label: 'Текст акта', long: true},
  {key: 'warranty_terms', label: 'Условия гарантии', long: true},
]
type EditorSection = 'details' | 'receipt' | 'act' | 'warranty' | 'terms'
type DocumentType = 'receipt' | 'act' | 'warranty'
const sections: {key: EditorSection; label: string}[] = [
  {key: 'details', label: 'Реквизиты'}, {key: 'receipt', label: 'Квитанция'},
  {key: 'act', label: 'Акт'}, {key: 'warranty', label: 'Гарантия'},
  {key: 'terms', label: 'Сроки'},
]
const documentTypes: {key: DocumentType; label: string}[] = [
  {key: 'receipt', label: 'Квитанция'}, {key: 'act', label: 'Акт'},
  {key: 'warranty', label: 'Гарантийный талон'},
]
const sectionFields: Record<Exclude<EditorSection, 'terms'>, (keyof Documents)[]> = {
  details: ['workshop_name', 'address', 'phone', 'email', 'website'],
  receipt: ['receipt_terms'], act: ['act_terms'], warranty: ['warranty_terms'],
}

export default function DocumentSettingsTab({apiUrl, csrfToken, onDirty}: {
  apiUrl: string; csrfToken: string; onDirty: (dirty: boolean) => void
}) {
  const [original, setOriginal] = useState<Documents | null>(null)
  const [fields, setFields] = useState<Documents | null>(null)
  const [terms, setTerms] = useState<Term[]>([])
  const [previews, setPreviews] = useState<Preview[]>([])
  const [previewId, setPreviewId] = useState('')
  const [termId, setTermId] = useState<number | null>(null)
  const [termDraft, setTermDraft] = useState<TermDraft | null>(null)
  const [errors, setErrors] = useState<Record<string, string[]>>({})
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')
  const [pending, setPending] = useState(false)
  const [configured, setConfigured] = useState(false)
  const [editorSection, setEditorSection] = useState<EditorSection>('details')
  const [documentType, setDocumentType] = useState<DocumentType>('receipt')
  const [zoom, setZoom] = useState(100)
  const [previewHtml, setPreviewHtml] = useState('')
  const [previewError, setPreviewError] = useState('')
  const [previewLoading, setPreviewLoading] = useState(false)
  const [previewWidth, setPreviewWidth] = useState(640)
  const previewRef = useRef<HTMLDivElement>(null)
  const dirty = !!original && !!fields && JSON.stringify(original) !== JSON.stringify(fields)
  const termOriginal = terms.find(term => term.id === termId)
  const termDirty = !!termDraft && (!termOriginal || JSON.stringify(termDraft) !== JSON.stringify({
    days: String(termOriginal.days), label: termOriginal.label, sort_order: String(termOriginal.sort_order),
    is_default: termOriginal.is_default, is_active: termOriginal.is_active,
  }))

  useEffect(() => {
    const controller = new AbortController()
    fetch(apiUrl, {credentials: 'same-origin', signal: controller.signal, headers: {'Accept': 'application/json'}})
      .then(async response => {if (!response.ok) throw new Error('Не удалось загрузить документы.'); return response.json() as Promise<Payload>})
      .then(result => {
        setOriginal(result.documents); setFields(result.documents); setConfigured(result.configured)
        setTerms(result.warranty_terms); setPreviews(result.preview_orders)
        setPreviewId(result.preview_orders[0] ? String(result.preview_orders[0].id) : '')
      })
      .catch(reason => {if (!controller.signal.aborted) setError(reason.message)})
    return () => controller.abort()
  }, [apiUrl])
  useEffect(() => {onDirty(dirty || termDirty); return () => onDirty(false)}, [dirty, termDirty, onDirty])
  useEffect(() => {
    const node = previewRef.current
    if (!node) return
    const observer = new ResizeObserver(() => setPreviewWidth(node.clientWidth))
    observer.observe(node)
    setPreviewWidth(node.clientWidth)
    return () => observer.disconnect()
  }, [fields])
  useEffect(() => {
    if (!fields) return
    const controller = new AbortController()
    const timer = window.setTimeout(async () => {
      setPreviewLoading(true); setPreviewError('')
      try {
        const response = await fetch(`${apiUrl}preview/`, {method: 'POST', credentials: 'same-origin', signal: controller.signal,
          headers: {'Content-Type': 'application/x-www-form-urlencoded', 'X-CSRFToken': csrfToken, 'Accept': 'application/json'},
          body: new URLSearchParams({...fields, document_type: documentType}).toString()})
        if (!response.ok) throw new Error('Предпросмотр временно недоступен.')
        const result = await response.json()
        setPreviewHtml(result.html)
      } catch {if (!controller.signal.aborted) setPreviewError('Предпросмотр временно недоступен.')}
      finally {if (!controller.signal.aborted) setPreviewLoading(false)}
    }, 220)
    return () => {window.clearTimeout(timer); controller.abort()}
  }, [apiUrl, csrfToken, fields, documentType])

  async function saveDocuments(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (!fields || pending) return
    setPending(true); setErrors({}); setError(''); setNotice('')
    try {
      const response = await fetch(`${apiUrl}update/`, {method: 'POST', credentials: 'same-origin',
        headers: {'Content-Type': 'application/x-www-form-urlencoded', 'X-CSRFToken': csrfToken, 'Accept': 'application/json'},
        body: new URLSearchParams(fields).toString()})
      const result = await response.json()
      if (!response.ok) {setErrors(result.errors || {}); setError(result.error || 'Проверьте поля формы.'); return}
      setOriginal(result.documents); setFields(result.documents); setConfigured(true); setNotice('Реквизиты и тексты документов сохранены.')
    } catch {setError('Не удалось получить ответ. Проверьте данные перед повтором.')}
    finally {setPending(false)}
  }

  async function saveTerm(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (!termDraft || pending) return
    setPending(true); setErrors({}); setError(''); setNotice('')
    const body = new URLSearchParams({days: termDraft.days, label: termDraft.label, sort_order: termDraft.sort_order})
    if (termDraft.is_default) body.set('is_default', 'on')
    if (termDraft.is_active) body.set('is_active', 'on')
    try {
      const response = await fetch(termId === null ? `${apiUrl}warranty-terms/` : `${apiUrl}warranty-terms/${termId}/`,
        {method: 'POST', credentials: 'same-origin',
          headers: {'Content-Type': 'application/x-www-form-urlencoded', 'X-CSRFToken': csrfToken, 'Accept': 'application/json'}, body})
      const result = await response.json()
      if (!response.ok) {setErrors(result.errors || {}); setError(result.error || 'Проверьте срок гарантии.'); return}
      const saved = result.term as Term
      setTerms(current => [...current.filter(term => term.id !== saved.id).map(term => saved.is_default ? {...term, is_default: false} : term), saved]
        .sort((a, b) => a.sort_order - b.sort_order || a.days - b.days))
      setTermDraft(null); setTermId(null); setNotice('Срок гарантии сохранён.')
    } catch {setError('Не удалось получить ответ. Повторите сохранение с теми же данными.')}
    finally {setPending(false)}
  }

  function editTerm(term?: Term) {
    if (termDirty && !window.confirm('Несохранённые изменения срока гарантии будут потеряны. Продолжить?')) return
    setErrors({}); setError(''); setNotice('')
    setTermId(term?.id ?? null)
    setTermDraft(term ? {days: String(term.days), label: term.label, sort_order: String(term.sort_order),
      is_default: term.is_default, is_active: term.is_active} : blankTerm())
  }

  const realPreview = previews.find(order => String(order.id) === previewId)
  const activeFields = editorSection === 'terms' ? [] : documentFields.filter(field => sectionFields[editorSection].includes(field.key))
  const scale = Math.min(1, Math.max(0.25, (previewWidth - 24) / 794)) * zoom / 100
  return <div className="repair-document-settings">
    {!fields ? <section className="repair-panel" role="status">{error || 'Загружаем документы…'}</section> :
      <div className="repair-document-workbench">
        <section className="repair-panel repair-document-editor" aria-label="Редактор документов">
          <div className="repair-document-editor-head"><div><h2>Содержание и реквизиты</h2></div>
            <span className={`repair-document-save-state${dirty || termDirty ? ' is-dirty' : ''}`}>{dirty || termDirty ? 'Не сохранено' : 'Сохранено'}</span></div>
          <div className="repair-document-section-tabs" role="tablist" aria-label="Группа настроек">
            {sections.map(section => <button key={section.key} type="button" role="tab" aria-selected={editorSection === section.key}
              onClick={() => setEditorSection(section.key)}>{section.label}</button>)}
          </div>
          {editorSection === 'terms' ? <div className="repair-document-terms-panel">
            <p className="repair-payroll-note">Срок по умолчанию применяется к новым ремонтам. У уже созданных заказов срок хранится отдельно.</p>
            <div className="repair-document-term-list">{terms.map(term => <div key={term.id} className="repair-document-term">
              <span><strong>{term.label || `${term.days} дней`}</strong> · {term.days} дней{term.is_default ? ' · по умолчанию' : ''}{!term.is_active ? ' · неактивен' : ''}</span>
              <button type="button" onClick={() => editTerm(term)}>Изменить</button>
            </div>)}{terms.length === 0 && <p className="repair-payroll-note">Сроки гарантии ещё не заданы.</p>}</div>
            <button type="button" className="repair-document-secondary" onClick={() => editTerm()}>Добавить срок</button>
            {termDraft && <form className="repair-document-term-form" onSubmit={saveTerm}>
              <h3>{termId === null ? 'Новый срок гарантии' : 'Изменить срок гарантии'}</h3>
              <div className="repair-document-fields">
                <label>Дней<input required type="number" min={0} value={termDraft.days} onChange={event => setTermDraft({...termDraft, days: event.target.value})}/>{errors.days?.map(message => <small role="alert" key={message}>{message}</small>)}</label>
                <label>Название<input maxLength={100} value={termDraft.label} onChange={event => setTermDraft({...termDraft, label: event.target.value})}/>{errors.label?.map(message => <small role="alert" key={message}>{message}</small>)}</label>
                <label>Порядок<input type="number" min={0} value={termDraft.sort_order} onChange={event => setTermDraft({...termDraft, sort_order: event.target.value})}/>{errors.sort_order?.map(message => <small role="alert" key={message}>{message}</small>)}</label>
                <label className="repair-document-check"><input type="checkbox" checked={termDraft.is_default} onChange={event => setTermDraft({...termDraft, is_default: event.target.checked})}/>По умолчанию</label>
                <label className="repair-document-check"><input type="checkbox" checked={termDraft.is_active} onChange={event => setTermDraft({...termDraft, is_active: event.target.checked})}/>Активен</label>
              </div>
              <div className="repair-settings-actions"><button type="button" className="repair-document-secondary" onClick={() => {if (!termDirty || window.confirm('Отменить несохранённые изменения?')) {setTermDraft(null); setTermId(null)}}}>Отмена</button>
                <button type="submit" disabled={pending || !termDirty}>{pending ? 'Сохраняем…' : 'Сохранить срок'}</button></div>
            </form>}
          </div> : <form className="repair-document-edit-form" onSubmit={saveDocuments}>
            {editorSection === 'details' && <p className="repair-payroll-note">Пустые адрес и телефон берутся из основных настроек мастерской.</p>}
            <div className={`repair-document-fields document-fields-${editorSection}`}>{activeFields.map(field => <label key={field.key}>{field.label}
              {field.long ? <textarea rows={8} value={fields[field.key]} onChange={event => setFields({...fields, [field.key]: event.target.value})}/> :
                <input required={field.key === 'workshop_name'} maxLength={field.max} type={field.key === 'email' ? 'email' : 'text'}
                  value={fields[field.key]} onChange={event => setFields({...fields, [field.key]: event.target.value})}/>}
              {errors[field.key]?.map(message => <small role="alert" key={message}>{message}</small>)}
            </label>)}</div>
            {errors.__all__?.map(message => <p role="alert" key={message} className="repair-action-feedback is-error">{message}</p>)}
            <div className="repair-settings-actions"><button type="submit" disabled={!dirty || pending}>{pending ? 'Сохраняем…' : 'Сохранить изменения'}</button></div>
          </form>}
          {error && <p role="alert" className="repair-action-feedback is-error">{error}</p>}
          {notice && <p role="status" className="repair-action-feedback">{notice}</p>}
        </section>
        <section className="repair-panel repair-document-preview" aria-label="Живой предпросмотр">
          <div className="repair-document-preview-head"><div><h2>Предпросмотр документа</h2></div>
            <span className="repair-document-demo-badge">Образец · A4</span></div>
          <div className="repair-document-preview-controls"><div className="repair-document-type-switch" role="tablist" aria-label="Тип документа">
            {documentTypes.map(type => <button type="button" role="tab" key={type.key} aria-selected={documentType === type.key}
              onClick={() => setDocumentType(type.key)}>{type.label}</button>)}
          </div><label>Масштаб<select aria-label="Масштаб предпросмотра" value={zoom} onChange={event => setZoom(Number(event.target.value))}>
            <option value={75}>75%</option><option value={100}>100%</option><option value={125}>125%</option>
          </select></label></div>
          <div className="repair-document-paper-viewport" ref={previewRef}>
            <div className="repair-document-paper-space" style={{width: 794 * scale, height: 1123 * scale}}>
              <div className="repair-document-paper" style={{transform: `scale(${scale})`}}>
                {previewHtml ? <iframe title={`Демонстрационный ${documentTypes.find(type => type.key === documentType)?.label}`} srcDoc={previewHtml} sandbox=""/> :
                  <div className="repair-document-paper-loading">Создаём предпросмотр…</div>}
              </div>
            </div>
          </div>
          {previewLoading && <p className="repair-document-preview-status" role="status">Обновляем предпросмотр…</p>}
          {previewError && <p className="repair-action-feedback is-error" role="alert">{previewError}</p>}
          <p className="repair-document-preview-note">Образец показывает расположение текста при печати. Данные клиента, устройство и суммы — демонстрационные.</p>
          <details className="repair-document-real-print"><summary>Открыть реальный документ заказа</summary>
            {previews.length ? <><label className="repair-document-preview-select">Заказ<select value={previewId} onChange={event => setPreviewId(event.target.value)}>
              {previews.map(order => <option key={order.id} value={order.id}>{order.number} · {order.device}</option>)}
            </select></label>{realPreview && <div className="repair-document-preview-links">
              <a href={realPreview.receipt_url} target="_blank" rel="noopener noreferrer">Квитанция</a>
              <a href={realPreview.act_url} target="_blank" rel="noopener noreferrer">Акт</a>
              <a href={realPreview.warranty_url} target="_blank" rel="noopener noreferrer">Гарантийный талон</a>
            </div>}</> : <p className="repair-payroll-note">Нет заказов для печати.</p>}
            {!configured && <p className="repair-payroll-note">Перед печатью сохраните реквизиты мастерской.</p>}
          </details>
        </section>
      </div>}
  </div>
}
