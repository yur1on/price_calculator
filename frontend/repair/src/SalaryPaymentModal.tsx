import {useEffect, useRef, useState, type FormEvent} from 'react'
import {loadPayrollPaymentOptions, postPayrollPayment, type PayrollPaymentOptions} from './api'

type Props = {
  apiUrl: string
  csrfToken: string
  initialEmployee: number | null
  onClose: () => void
  onSaved: (employeeId: number) => void
}

export default function SalaryPaymentModal({apiUrl, csrfToken, initialEmployee, onClose, onSaved}: Props) {
  const [options, setOptions] = useState<PayrollPaymentOptions | null>(null)
  const [employee, setEmployee] = useState('')
  const [date, setDate] = useState('')
  const [value, setValue] = useState('')
  const [comment, setComment] = useState('')
  const [error, setError] = useState('')
  const [saving, setSaving] = useState(false)
  const dialog = useRef<HTMLDivElement>(null)
  const firstInput = useRef<HTMLSelectElement>(null)

  useEffect(() => {
    let active = true
    loadPayrollPaymentOptions(`${apiUrl}options/`).then(data => {
      if (!active) return
      setOptions(data)
      setDate(data.today)
      setEmployee(String(data.employees.some(row => row.id === initialEmployee) ? initialEmployee : data.employees[0]?.id || ''))
    }).catch(reason => {if (active) setError(reason instanceof Error ? reason.message : 'Не удалось открыть форму выплаты.')})
    return () => {active = false}
  }, [apiUrl, initialEmployee])

  useEffect(() => {if (options) firstInput.current?.focus()}, [options])
  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      if (event.key === 'Escape') {event.preventDefault(); dismiss(); return}
      if (event.key !== 'Tab' || !dialog.current) return
      const items = Array.from(dialog.current.querySelectorAll<HTMLElement>('button:not([disabled]), input:not([disabled]), select:not([disabled]), textarea:not([disabled])'))
      if (!items.length) return
      if (event.shiftKey && document.activeElement === items[0]) {event.preventDefault(); items[items.length - 1].focus()}
      else if (!event.shiftKey && document.activeElement === items[items.length - 1]) {event.preventDefault(); items[0].focus()}
    }
    document.addEventListener('keydown', onKey)
    return () => document.removeEventListener('keydown', onKey)
  })

  function dismiss() {
    if (saving) return
    if ((value || comment || (options && (date !== options.today || employee !== String(initialEmployee || options.employees[0]?.id || '')))) &&
      !window.confirm('Закрыть форму? Несохранённые данные будут потеряны.')) return
    onClose()
  }

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (!options || saving) return
    const fields = new FormData(event.currentTarget)
    setSaving(true); setError('')
    try {
      await postPayrollPayment(apiUrl, {employee: String(fields.get('employee') || ''), date: String(fields.get('date') || ''),
        amount: String(fields.get('amount') || ''), comment: String(fields.get('comment') || '')}, options.token, csrfToken)
      onSaved(Number(fields.get('employee')))
    } catch (reason) {setError(reason instanceof Error ? reason.message : 'Не удалось провести выплату.')}
    finally {setSaving(false)}
  }

  const selected = options?.employees.find(row => String(row.id) === employee)
  return <div className="repair-payroll-backdrop" onMouseDown={event => {if (event.target === event.currentTarget) dismiss()}}>
    <div ref={dialog} className="repair-payroll-modal payroll-payment-dialog" role="dialog" aria-modal="true" aria-labelledby="payroll-payment-title">
      <div className="payroll-form-heading"><div><h2 id="payroll-payment-title">Выплатить зарплату</h2><p>Сотрудник, сумма и дата выплаты</p></div><button type="button" className="repair-intake-close" aria-label="Закрыть" disabled={saving} onClick={dismiss}>×</button></div>
      {!options ? <p role="status">Загружаем форму…</p> : <form onSubmit={submit}>
        <label>Сотрудник<select ref={firstInput} name="employee" required value={employee} onChange={event => setEmployee(event.target.value)}>
          {options.employees.map(row => <option key={row.id} value={row.id}>{row.name}</option>)}
        </select></label>
        {selected && <p className="repair-payroll-note">{selected.debt === '0.00' ? 'Нет задолженности' : `${selected.settlement?.label || 'Текущий баланс'}: ${(selected.settlement?.amount || selected.debt).replace('.', ',')} BYN`}</p>}
        <div className="payroll-date-grid"><label>Дата<input name="date" type="date" required value={date} onChange={event => setDate(event.target.value)}/></label>
        <label>Сумма<input name="amount" type="number" min="0.01" step="0.01" required value={value} onChange={event => setValue(event.target.value)}/></label></div>
        <label>Комментарий<textarea name="comment" rows={3} value={comment} onChange={event => setComment(event.target.value)}/></label>
        <p className="repair-payroll-note">Выплата учитывается в общем долге сотруднику и не закрепляется за расчётным периодом.</p>
        {error && <p role="alert" className="repair-payroll-error">{error}</p>}
        <div className="repair-payroll-modal-actions"><button type="button" onClick={dismiss} disabled={saving}>Отмена</button>
          <button type="submit" disabled={saving || !employee}>{saving ? 'Сохраняем…' : 'Выплатить'}</button></div>
      </form>}
      {!options && error && <p role="alert" className="repair-payroll-error">{error}</p>}
      {!options && <button type="button" onClick={dismiss}>Закрыть</button>}
    </div>
  </div>
}
