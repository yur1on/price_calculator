import {useEffect, useRef, useState, type FormEvent} from 'react'
import {ArrowDownToLine, ArrowUpFromLine, FileSpreadsheet, ShieldCheck} from 'lucide-react'
import PageHelp from './PageHelp'
import './ClientTransferTab.css'

const fields = {
  name: 'Имя', phone: 'Телефон', additional_phone: 'Дополнительный телефон',
  email: 'Email', source: 'Источник', city: 'Город', note: 'Заметка',
}
type Field = keyof typeof fields
type Mapping = Partial<Record<Field, number>>
type Scan = {headers: string[]; row_count: number; mapping: Mapping}
type RowStatus = 'ready' | 'conflict' | 'existing' | 'error' | 'skipped' | 'changed' | 'created'
type Row = {number: number; values: Record<Field, string>; state: RowStatus; message: string}
type Report = {rows: Row[]; counts: Partial<Record<RowStatus, number>>}
type Preview = Report & {preview_token: string}
const statuses: Record<RowStatus, string> = {
  ready: 'Можно добавить', conflict: 'Проверьте номер', existing: 'Уже в базе',
  error: 'Есть ошибка', skipped: 'Пропущено', changed: 'Нужна повторная проверка', created: 'Добавлено',
}
const pageSize = 20

function downloadReport(rows: Row[]) {
  // A correction report may be opened as a spreadsheet, so escape formula-like values.
  const cell = (value: string) => '"' + (/^[\s]*[=+@-]|^[\t\r\n]/.test(value) ? "'" : '') + value.replaceAll('"', '""') + '"'
  const headings = ['Строка', ...Object.values(fields), 'Статус', 'Причина']
  const contents = rows.map(row => [
    String(row.number), ...Object.keys(fields).map(field => row.values[field as Field]),
    statuses[row.state], row.message,
  ])
  const csv = [headings, ...contents].map(row => row.map(cell).join(';')).join('\r\n')
  const url = URL.createObjectURL(new Blob(['\uFEFF', csv], {type: 'text/csv;charset=utf-8'}))
  const link = document.createElement('a')
  link.href = url
  link.download = 'client-import-review.csv'
  link.click()
  window.setTimeout(() => URL.revokeObjectURL(url), 1000)
}

export default function ClientTransferTab({apiUrl, csrfToken}: {apiUrl: string; csrfToken: string}) {
  const [file, setFile] = useState<File | null>(null)
  const [scan, setScan] = useState<Scan | null>(null)
  const [mapping, setMapping] = useState<Mapping>({})
  const [preview, setPreview] = useState<Preview | null>(null)
  const [result, setResult] = useState<Report | null>(null)
  const [approved, setApproved] = useState<number[]>([])
  const [loading, setLoading] = useState('')
  const [error, setError] = useState('')
  const [reviewOnly, setReviewOnly] = useState(false)
  const [page, setPage] = useState(0)
  const requestLock = useRef(false)
  const reportHeading = useRef<HTMLHeadingElement>(null)
  const report = result || preview

  useEffect(() => {
    if (report) reportHeading.current?.focus()
  }, [report])

  function resetReport() {
    setPreview(null); setResult(null); setApproved([]); setPage(0); setReviewOnly(false); setError('')
  }

  async function post<T>(action: string, uploaded: File, values: Record<string, string> = {}): Promise<T> {
    const body = new FormData()
    body.append('file', uploaded)
    for (const [key, value] of Object.entries(values)) body.append(key, value)
    const response = await fetch(apiUrl + action + '/', {
      method: 'POST', credentials: 'same-origin',
      headers: {'X-CSRFToken': csrfToken, Accept: 'application/json'}, body,
    })
    const data = await response.json().catch(() => null)
    if (!response.ok || !data) throw new Error(data?.error || 'Операция недоступна. Проверьте вход в CRM и повторите попытку.')
    return data as T
  }

  async function run(label: string, operation: () => Promise<void>) {
    if (requestLock.current) return
    requestLock.current = true
    setError(''); setLoading(label)
    try {await operation()}
    catch (reason) {setError(reason instanceof Error ? reason.message : 'Не удалось выполнить операцию.')}
    finally {requestLock.current = false; setLoading('')}
  }

  async function scanFile(uploaded: File) {
    setFile(uploaded); setScan(null); setMapping({}); resetReport()
    await run('Читаем файл…', async () => {
      const parsed = await post<Scan>('scan', uploaded)
      setScan(parsed); setMapping(parsed.mapping)
    })
  }

  function checkRows(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (!file) return
    resetReport()
    void run('Проверяем строки…', async () => {
      setPreview(await post<Preview>('preview', file, {mapping: JSON.stringify(mapping)}))
    })
  }

  function applyImport() {
    if (!file || !preview || result) return
    void run('Добавляем клиентов…', async () => {
      const imported = await post<Report>('apply', file, {
        mapping: JSON.stringify(mapping), preview_token: preview.preview_token, approvals: JSON.stringify(approved),
      })
      setResult(imported); setPage(0); setReviewOnly(false)
    })
  }

  const reviewRows = report?.rows.filter(row => ['conflict', 'changed', 'skipped', 'error'].includes(row.state)) || []
  const visible = reviewOnly ? reviewRows : (report?.rows || [])
  const mapped = Object.values(mapping).filter(index => index !== undefined)
  const mappingReady = mapping.name !== undefined && mapping.phone !== undefined && new Set(mapped).size === mapped.length
  const importCount = (preview?.counts.ready || 0) + approved.length
  const busy = Boolean(loading)

  return <div className="client-transfer">
    <PageHelp topic="client-transfer">
      <p><strong>Как перенести клиентов.</strong> Выгрузите список клиентов из прежней CRM в CSV или Excel (.xlsx). Загрузите файл и проверьте, какие столбцы соответствуют имени и телефону.</p>
      <p>Нажмите «Проверить строки». Если одним номером пользуются разные люди, отметьте нужную строку галочкой «Добавить отдельно». Строки с ошибками можно скачать в CSV, исправить и загрузить повторно.</p>
      <p><strong>Какую выгрузку выбрать.</strong> «Скачать контакты» подходит для переноса списка клиентов. «Скачать с историей ремонтов» добавляет в Excel связанные листы с устройствами и заказами.</p>
      <p>Импорт из другой CRM пока поддерживает только контакты.</p>
    </PageHelp>
    <div className="client-transfer-overview">
      <section className="repair-panel client-transfer-card" aria-labelledby="client-transfer-import">
        <span className="client-transfer-icon"><ArrowUpFromLine size={20} aria-hidden="true"/></span>
        <div><h2 id="client-transfer-import">Импорт клиентов</h2>
          <p>Загрузите контакты из другой CRM или своей таблицы.</p>
          <label className="client-transfer-upload">
            <input type="file" accept=".csv,.xlsx" aria-label="Файл клиентской базы" disabled={busy}
              onChange={event => {const next = event.target.files?.[0]; if (next) void scanFile(next); event.target.value = ''}}/>
            <FileSpreadsheet size={17} aria-hidden="true"/>{file ? 'Выбрать другой файл' : 'Выбрать файл'}
          </label>
          <small>{file ? file.name : 'До 2 МБ и 1 000 строк. Для XLSX используется первый лист.'}</small>
        </div>
      </section>
      <section className="repair-panel client-transfer-card is-export" aria-labelledby="client-transfer-export">
        <span className="client-transfer-icon"><ArrowDownToLine size={20} aria-hidden="true"/></span>
        <div><h2 id="client-transfer-export">Экспорт данных мастерской</h2>
          <div className="client-transfer-downloads">
            <a className="client-transfer-button" href={apiUrl + 'repair-history.xlsx'} download>Скачать с историей ремонтов</a>
            <a className="client-transfer-secondary" href={apiUrl + 'export.xlsx'} download>Скачать контакты</a>
          </div>
        </div>
      </section>
    </div>
    {scan && <form className="repair-panel client-transfer-step" onSubmit={checkRows}>
      <div className="client-transfer-heading"><div><h2>Соответствие столбцов</h2>
        <p>Строк в файле: {scan.row_count}. Имя и телефон обязательны.</p></div>
        <button className="client-transfer-button" type="submit" disabled={busy || !mappingReady}>Проверить строки</button>
      </div>
      <div className="client-transfer-mapping">
        {(Object.entries(fields) as [Field, string][]).map(([field, title]) => <label key={field} htmlFor={`transfer-${field}`}>{title}
          <select id={`transfer-${field}`} value={mapping[field] ?? ''} disabled={busy}
            onChange={event => {
              setMapping({...mapping, [field]: event.target.value === '' ? undefined : Number(event.target.value)})
              resetReport()
            }}>
            <option value="">Пропустить</option>
            {scan.headers.map((header, index) => <option key={index} value={index}>{index + 1}. {header}</option>)}
          </select>
        </label>)}
      </div>
      {mapped.length !== new Set(mapped).size && <p role="alert">Назначьте каждому полю свой столбец.</p>}
    </form>}
    {report && <section className="repair-panel client-transfer-step" aria-labelledby="client-transfer-report">
      <div className="client-transfer-heading"><div><h2 id="client-transfer-report" ref={reportHeading} tabIndex={-1}>{result ? 'Результат импорта' : 'Предпросмотр импорта'}</h2>
        {!result && <p>Если общий номер принадлежит разным клиентам, отметьте нужные строки. Существующие карточки останутся без изменений.</p>}
        {result && <p role="status">Добавлено клиентов: {result.counts.created || 0}.</p>}
      </div>
      {reviewRows.length > 0 && <button type="button" className="client-transfer-secondary" onClick={() => downloadReport(reviewRows)}>Скачать проблемные строки CSV</button>}
      </div>
      <ul className="client-transfer-counts" aria-label="Сводка">
        {(Object.keys(statuses) as RowStatus[]).filter(state => report.counts[state]).map(state =>
          <li key={state} data-state={state}>{statuses[state]} <strong>{report.counts[state]}</strong></li>)}
      </ul>
      {reviewRows.length > 0 && <label className="client-transfer-check"><input type="checkbox" checked={reviewOnly}
        onChange={event => {setReviewOnly(event.target.checked); setPage(0)}}/> Только строки для проверки</label>}
      <ul className="client-transfer-rows" aria-label="Строки импорта">
        {visible.slice(page * pageSize, (page + 1) * pageSize).map(row => <li key={row.number}>
          <span className="client-transfer-number" title="Номер строки">{row.number}</span>
          <div className="client-transfer-contact"><strong>{row.values.name || 'Без имени'}</strong>
            <span>{[row.values.phone, row.values.email].filter(Boolean).join(' · ')}</span></div>
          <div className="client-transfer-row-state"><span data-state={row.state}>{statuses[row.state]}</span>
            {row.message && <small>{row.message}</small>}</div>
          {!result && row.state === 'conflict' && <label className="client-transfer-check">
            <input type="checkbox" disabled={busy} checked={approved.includes(row.number)}
              onChange={event => setApproved(current => event.target.checked ? [...current, row.number] : current.filter(value => value !== row.number))}/>
            Добавить отдельно<span className="client-transfer-sr"> · строка {row.number}</span>
          </label>}
        </li>)}
      </ul>
      {visible.length > pageSize && <div className="client-transfer-pagination">
        <button type="button" className="client-transfer-secondary" disabled={page === 0} onClick={() => setPage(page - 1)}>Назад</button>
        <span>{page + 1} из {Math.ceil(visible.length / pageSize)}</span>
        <button type="button" className="client-transfer-secondary" disabled={(page + 1) * pageSize >= visible.length} onClick={() => setPage(page + 1)}>Далее</button>
      </div>}
      {!result && <div className="client-transfer-confirm">
        <button type="button" className="client-transfer-button" disabled={busy || !importCount} onClick={applyImport}>Импортировать ({importCount})</button>
      </div>}
    </section>}
    {loading && <p role="status" className="repair-action-feedback">{loading}</p>}
    {error && <p role="alert" className="repair-action-feedback is-error">{error}</p>}
    <p className="client-transfer-safety"><ShieldCheck size={17} aria-hidden="true"/> Импорт и экспорт доступны владельцу мастерской.</p>
  </div>
}
