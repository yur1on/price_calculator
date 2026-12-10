import {useState} from 'react'
import {Plus, ReceiptText, Trash2} from 'lucide-react'
import {workTotal} from './workTotal'

export type ManualPartCost = {name: string; cost: string}
export type ManualPartDraft = ManualPartCost & {key: string}
const maxPurchases = 20

export function validManualPartCosts(rows: ManualPartDraft[]) {
  if (!rows.every(({name, cost}) => name.trim() && /^[0-9]{1,10}(?:[.,][0-9]{1,2})?$/.test(cost.trim()) && Number(cost.replace(',', '.')) > 0)) return false
  return Number(manualTotal(rows)) <= 9999999999.99
}

function manualTotal(rows: ManualPartDraft[]) {
  return workTotal('0', rows.map(row => ({quantity: '1', unit_price: row.cost.trim()})))
}

type Props = {rows: ManualPartDraft[]; onChange: (rows: ManualPartDraft[]) => void; disabled: boolean; currency: string}

export default function ManualPartCosts({rows, onChange, disabled, currency}: Props) {
  const [selectedKey, setSelectedKey] = useState<string | null>(null)
  const total = rows.length && validManualPartCosts(rows) ? manualTotal(rows) : null
  function update(key: string, fields: Partial<ManualPartCost>) {
    onChange(rows.map(row => row.key === key ? {...row, ...fields} : row))
  }
  return <div className="repair-direct-purchase">
    {rows.length > 0 && <div className="repair-direct-purchase-panel">
      <h4><ReceiptText size={16} aria-hidden="true"/> Покупки без склада</h4>
      <p>Укажите фактическую закупку под этот заказ. Затраты появятся в финансах после выдачи, сумма для клиента останется прежней.</p>
      {rows.map(row => <div className="repair-direct-purchase-row" key={row.key}>
        <label>Название запчасти<input value={row.name} placeholder="Например, дисплей" maxLength={180} disabled={disabled} autoFocus={selectedKey === row.key} onChange={event => update(row.key, {name: event.target.value})}/></label>
        <label>Сумма закупки, {currency}<input value={row.cost} placeholder="0,00" inputMode="decimal" maxLength={13} disabled={disabled} onChange={event => update(row.key, {cost: event.target.value})}/></label>
        <button className="repair-completion-icon-button is-danger" type="button" title="Убрать покупку" aria-label={row.name ? `Убрать покупку «${row.name}»` : 'Убрать покупку'} disabled={disabled} onClick={() => onChange(rows.filter(item => item.key !== row.key))}><Trash2 size={17} aria-hidden="true"/></button>
      </div>)}
      <p>Детали, выбранные со склада, учитываются автоматически.</p>
      {total !== null && <div className="repair-direct-purchase-total"><span>Себестоимость без склада</span><strong>{total.replace('.', ',')} {currency}</strong></div>}
    </div>}
    <button type="button" className="repair-completion-add repair-direct-purchase-add" disabled={disabled || rows.length >= maxPurchases} onClick={() => {
      const key = crypto.randomUUID()
      setSelectedKey(key)
      onChange([...rows, {key, name: '', cost: ''}])
    }}><Plus size={16} aria-hidden="true"/>{rows.length ? 'Добавить ещё покупку' : 'Записать покупку без склада'}</button>
  </div>
}
