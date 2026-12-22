export type SalarySettlement = {kind: string; label: string; amount: string}
export type Section = 'overview' | 'orders' | 'clients' | 'services' | 'stock' | 'suppliers' | 'analytics' | 'finance' | 'payroll' | 'staff' | 'settings'
export type RepairContext = {
  planning_links?: Array<{title: string; url: string; kind: string}>
  organization: {name: string; slug: string; logo_url: string | null}
  role: {code: 'owner' | 'admin' | 'master'; label: string}
  sections: Record<Section, boolean>
  finance_mode: 'overview' | 'entries' | 'none'
  payroll_mode: 'full' | 'distributed' | 'none'
  can_view_distributions: boolean
}
export type RepairDashboard = {
  timezone: string
  today: string
  counts: {all: number; active: number; working: number; new: number; in_progress: number; ready: number; issued: number; issued_today: number}
  recent_orders: Array<{
    id: number; number: string; client: string | null; device: string; issue_description: string | null
    assignee: string | null; status: string; status_label: string; status_color: string | null
    accepted_at: string; url: string; react_url: string
  }>
}
export type RepairFinanceRow = {
  id: number
  date: string
  description: string
  order_number: string | null
  order_url: string | null
  employee: string | null
  revenue: string
  paid: string | null
  part_cost: string
  manual_part_cost: string
  manual_parts: Array<{name: string; cost: string}>
  master_salary: string
  workshop_profit: string
  works: Array<{name: string; total: string}>
  parts: Array<{name: string; cost: string}>
}

type FinancePagination = {page: number; total: number; total_pages: number; has_next: boolean; has_previous: boolean}

export type RepairFinanceOverview = {
  can_manage_entries: boolean
  period: {preset: 'today' | 'week' | 'month' | 'last_month' | 'custom'; from: string; to: string; today: string; timezone: string}
  summary: {revenue: string; parts: string; margin: string; salary: string; repair_profit: string; expenses: string; other_income: string; net_profit: string}
  chart_data: Array<{label: string; start: string; end: string; revenue: string; other_income: string; expenses: string; net_profit: string; bar_percent: {revenue: number; other_income: number; expenses: number}}>
  expense_categories: Array<{name: string; total: string; percent: number}>
  repairs: {items: RepairFinanceRow[]; pagination: FinancePagination}
  operations: {items: Array<{date: string; type: string; category: string; description: string; amount: string; repair: string; employee: string; entry_kind: FinanceEntryKind | null; entry_id: number | null}>; pagination: FinancePagination}
}

export type PayrollPagination = {page: number; total: number; total_pages: number; has_next: boolean; has_previous: boolean}
export type PayrollPeriod = {id: number; start_date: string; end_date: string; status: 'open' | 'closed'; status_label: string; calculated_at: string | null; comment: string}
export type PayrollPeriodList = {periods: Array<PayrollPeriod & {employee_count: number; accrued: string; paid_in_dates: string; date_difference: string}>; status: string; pagination: PayrollPagination; can_manage: boolean; can_pay: boolean; can_adjust?: boolean; conflicting_open_periods?: Array<{id: number; start_date: string; end_date: string}>; confirmed_accrued?: string; actual_paid?: string}
export type PayrollPeriodDetail = {payment_history: {items: Array<{id: number; employee: string; date: string; comment: string; amount: string}>; pagination: PayrollPagination}; corrections: Array<{id: number; employee: string; date: string; order: string; reason: string; amount: string}>; summary: {accrued: string; paid: string; debt: string; advance: string; distributed: string; adjustments: string}; period: PayrollPeriod; query: string; payment_note: string; employees: Array<{id: number; name: string; repairs_count: number; accrued: string; distributed_costs: string; paid_in_dates: string; current_debt: string; settlement?: SalarySettlement; next_payment_date: string | null}>; pagination: PayrollPagination}
export type PayrollEmployeeDetail = {breakdown: {before_expenses: string; expense_effect: string; margin: string; percent: string; adjustments: string; paid_in_period: string; payable: string; advance: string}; corrections: Array<{id: number; date: string; order: string; reason: string; amount: string}>; period: PayrollPeriod; employee: {id: number; name: string}; accrued: string; distributed_costs: string; total_accrued: string; total_paid: string; current_debt: string; settlement?: SalarySettlement; distributions: Array<{name: string; amount: string; part_number: number; parts_count: number}>; repairs: {items: Array<{date: string; description: string; revenue: string; parts_cost: string; salary_base: string; percent: string; salary_amount: string}>; pagination: PayrollPagination}; payments: {items: Array<{date: string; amount: string; comment: string}>; pagination: PayrollPagination}; payment_history: {items: Array<{id: number; date: string; amount: string; comment: string}>; pagination: PayrollPagination}; payment_note: string}
export type PayrollPaymentOptions = {token: string; today: string; employees: Array<{id: number; name: string; debt: string; settlement?: SalarySettlement}>}
export async function loadPayrollPaymentOptions(url: string): Promise<PayrollPaymentOptions> {
  const response = await fetch(url, {credentials: 'same-origin', headers: {Accept: 'application/json'}})
  const data = await response.json().catch(() => null) as PayrollPaymentOptions & {error?: string} | null
  if (!response.ok || !data?.token) throw new Error(data?.error || 'Не удалось открыть форму выплаты.')
  return data
}
export async function postPayrollPayment(url: string, fields: {employee: string; date: string; amount: string; comment: string}, token: string, csrfToken: string): Promise<{payment: {id: number}; current_debt: string; settlement?: SalarySettlement}> {
  let response: Response
  try { response = await fetch(url, {method: 'POST', credentials: 'same-origin', headers: {'Content-Type': 'application/x-www-form-urlencoded', Accept: 'application/json', 'X-CSRFToken': csrfToken}, body: new URLSearchParams({...fields, token})}) }
  catch { throw new Error('Ответ сервера не получен. Повторите отправку с теми же данными и ключом.') }
  const data = await response.json().catch(() => null) as {payment?: {id: number}; current_debt?: string; error?: string; errors?: Record<string, string[]>} | null
  if (!response.ok || !data?.payment || data.current_debt === undefined) throw new Error(data?.error || Object.values(data?.errors || {}).flat().join(' ') || 'Не удалось провести выплату.')
  return {payment: data.payment, current_debt: data.current_debt}
}
export async function loadPayrollPeriods(url: string, signal: AbortSignal): Promise<PayrollPeriodList> { return getJson<PayrollPeriodList>(url, signal) }
export async function loadPayrollPeriod(url: string, signal: AbortSignal): Promise<PayrollPeriodDetail> { return getJson<PayrollPeriodDetail>(url, signal) }
export async function loadPayrollCreationToken(url: string): Promise<string> {
  const response = await fetch(url, {credentials: 'same-origin', headers: {Accept: 'application/json'}})
  const data = await response.json().catch(() => null) as {token?: string; error?: string} | null
  if (!response.ok || !data?.token) throw new Error(data?.error || 'Не удалось открыть форму периода.')
  return data.token
}
export async function postPayrollPeriod(url: string, fields: {start_date: string; end_date: string; comment: string}, token: string, csrfToken: string): Promise<PayrollPeriod> {
  let response: Response
  try { response = await fetch(url, {method: 'POST', credentials: 'same-origin', headers: {'Content-Type': 'application/x-www-form-urlencoded', Accept: 'application/json', 'X-CSRFToken': csrfToken}, body: new URLSearchParams({...fields, token})}) }
  catch { throw new Error('Соединение прервалось. Повторите отправку с тем же ключом.') }
  const data = await response.json().catch(() => null) as {period?: PayrollPeriod; error?: string; errors?: Record<string, string[]>} | null
  if (!response.ok || !data?.period) throw new Error(data?.error || Object.values(data?.errors || {}).flat().join(' ') || 'Не удалось создать период.')
  return data.period
}
export async function postPayrollClose(url: string, csrfToken: string): Promise<PayrollPeriod> {
  const response = await fetch(url, {method: 'POST', credentials: 'same-origin', headers: {Accept: 'application/json', 'X-CSRFToken': csrfToken}})
  const data = await response.json().catch(() => null) as {period?: PayrollPeriod; error?: string; errors?: Record<string, string[]>} | null
  if (!response.ok || !data?.period) throw new Error(data?.error || Object.values(data?.errors || {}).flat().join(' ') || 'Не удалось закрыть период.')
  return data.period
}
export async function loadPayrollEmployee(url: string, signal: AbortSignal): Promise<PayrollEmployeeDetail> { return getJson<PayrollEmployeeDetail>(url, signal) }

export type DistributedExpenseRow = {id: number; name: string; category: string; source_expense: {id: number; description: string} | null; start_date: string; total_cost: string; periods_count: number; per_period_amount: string; used_periods: number; distributed_amount: string; remaining_amount: string; is_active: boolean; finished_at: string | null; comment: string; employees?: Array<{id: number; name: string}>}
export type DistributedExpenseList = {items: DistributedExpenseRow[]; query: string; status: string; can_create: boolean; pagination: PayrollPagination}
export type DistributedExpenseDetail = {expense: DistributedExpenseRow; allocations?: Array<{period: string; employee: string; amount: string; name_snapshot: string; part_number: number; parts_count: number; accounted_after: string; remaining_after: string}>}
export type DistributedExpenseOptions = {token: string; today: string; categories: Array<{id: number; name: string}>; sources: Array<{id: number; description: string; amount: string}>; employees: Array<{id: number; name: string}>}
export async function loadDistributedExpenses(url: string, signal: AbortSignal): Promise<DistributedExpenseList> { return getJson<DistributedExpenseList>(url, signal) }
export async function loadDistributedExpense(url: string, signal: AbortSignal): Promise<DistributedExpenseDetail> { return getJson<DistributedExpenseDetail>(url, signal) }
export async function loadDistributedExpenseOptions(url: string): Promise<DistributedExpenseOptions> {
  const response = await fetch(url, {credentials: 'same-origin', headers: {Accept: 'application/json'}})
  const data = await response.json().catch(() => null) as DistributedExpenseOptions & {error?: string} | null
  if (!response.ok || !data?.token) throw new Error(data?.error || 'Не удалось открыть форму.')
  return data
}
export async function createDistributedExpense(url: string, fields: {name: string; category: string; source_expense: string; employees: string[]; start_date: string; total_cost: string; periods_count: string; comment: string; is_active: boolean}, token: string, csrfToken: string): Promise<DistributedExpenseRow> {
  const body = new URLSearchParams({name: fields.name, category: fields.category, source_expense: fields.source_expense,
    start_date: fields.start_date, total_cost: fields.total_cost, periods_count: fields.periods_count,
    comment: fields.comment, token})
  fields.employees.forEach(id => body.append('employees', id))
  if (fields.is_active) body.set('is_active', 'on')
  let response: Response
  try {response = await fetch(url, {method: 'POST', credentials: 'same-origin', headers: {'Content-Type': 'application/x-www-form-urlencoded', Accept: 'application/json', 'X-CSRFToken': csrfToken}, body})}
  catch {throw new Error('Ответ сервера не получен. Повторите отправку с теми же данными и ключом.')}
  const data = await response.json().catch(() => null) as {expense?: DistributedExpenseRow; error?: string; errors?: Record<string, string[]>} | null
  if (!response.ok || !data?.expense) throw new Error(data?.error || Object.values(data?.errors || {}).flat().join(' ') || 'Не удалось создать расход.')
  return data.expense
}

export type FinanceEntryList = {
  kind: FinanceEntryKind; query: string; from: string; to: string
  entries: Array<FinanceEntry & {category_name: string}>
  can_create: boolean
  pagination: {page: number; total: number; total_pages: number; has_next: boolean; has_previous: boolean}
}
export async function loadFinanceEntries(url: string, signal: AbortSignal): Promise<FinanceEntryList> {
  return getJson<FinanceEntryList>(url, signal)
}
export type FinanceEntryKind = 'expense' | 'income'
export type FinanceEntryFields = {date: string; category: string; description: string; amount: string; comment: string}
export type FinanceEntry = {id: number; kind: FinanceEntryKind; date: string; category?: number; description: string; amount: string; comment: string}
export type FinanceCategory = {id: number; name: string}
export type FinanceEntryOptions = {token: string; today: string; categories: FinanceCategory[]}
export type FinanceEntryDetail = {entry: FinanceEntry; categories: FinanceCategory[]}
export class FinanceEntryValidationError extends Error {
  constructor(public readonly fields: Record<string, string[]>) {
    super(Object.values(fields).flat().join(' ') || 'Проверьте поля формы.')
  }
}
export class FinanceEntryNetworkError extends Error {}
export async function loadFinanceEntryOptions(url: string, signal: AbortSignal): Promise<FinanceEntryOptions> {
  return getJson<FinanceEntryOptions>(url, signal)
}
export async function loadFinanceEntry(url: string, signal: AbortSignal): Promise<FinanceEntryDetail> {
  return getJson<FinanceEntryDetail>(url, signal)
}
export async function saveFinanceEntry(url: string, fields: FinanceEntryFields, csrfToken: string, token?: string): Promise<{entry: FinanceEntry; created?: boolean}> {
  const body = new URLSearchParams({date: fields.date, description: fields.description, amount: fields.amount, comment: fields.comment})
  if (fields.category) body.set('category', fields.category)
  if (token) body.set('token', token)
  let response: Response
  try {
    response = await fetch(url, {method: 'POST', credentials: 'same-origin',
      headers: {'Content-Type': 'application/x-www-form-urlencoded', Accept: 'application/json', 'X-CSRFToken': csrfToken}, body})
  } catch { throw new FinanceEntryNetworkError('Ответ сервера не получен. Повторите отправку с теми же данными.') }
  if (response.redirected || response.status === 401) throw new Error('Сессия завершилась. Войдите повторно.')
  if (response.status === 403) throw new Error('Недостаточно прав или истекла защита формы.')
  if (response.status === 404) throw new Error('Запись недоступна.')
  if (response.status === 400 || response.status === 409) {
    const data = await response.json().catch(() => null) as {error?: string; errors?: Record<string, string[]>} | null
    if (data?.errors) throw new FinanceEntryValidationError(data.errors)
    throw new Error(data?.error || 'Не удалось сохранить запись.')
  }
  if (!response.ok) throw new Error('Не удалось сохранить запись.')
  return response.json() as Promise<{entry: FinanceEntry; created?: boolean}>
}

export type RepairOrderRow = {
  is_quick?: boolean
  id: number; number: string; accepted_at: string; client: string | null
  device: string; issue_description: string; status: string; status_label: string; status_color: string | null
  workflow_revision: number; status_action_url: string
  allowed_statuses: Array<{value: string; label: string; color: string; workflow_status_id?: string}>
  assignee: string | null; assignee_id: number | null; url: string; react_url: string
}
export type RepairOrderDetail = {
  is_quick?: boolean; quick_service_name?: string; internal_note?: string
  id: number; number: string; status: string; status_label: string; workflow_revision: number; timezone: string
  work_policy_version: number; task_api_url: string; agreement_api_url: string; task_can_manage: boolean
  accepted_at: string; ready_at: string | null; issued_at: string | null
  warranty_days: number; warranty_url: string | null
  document_urls: {receipt: string | null; act: string | null}
  document_unavailable_reason: string
  warranty_unavailable_reason: string
  client: {name: string | null; phone: string | null; react_url: string | null}
  device: {name: string | null; type: string | null; brand: string | null; model: string | null; serial_number: string | null; imei: string | null}
  issue_description: string | null; assignee: string | null
  works: Array<{id?: number; name: string; quantity?: string; unit_price?: string; total?: string; comment?: string; actions?: {update: {url: string; token: string}; delete: {url: string; token: string; blocked_reason?: string}} | null}>
  work_log: Array<{id: number; description: string; author: string; mine: boolean; created_at: string; task_id: number | null; price_item_id: number | null}>
  completion_result: {description: string; author: string | null; created_at: string} | null
  work_details_visible: boolean; parts_visible: boolean
  pricing: {currency: string; works_total: string | null; agreed_price: string | null; initial_price: string | null; final_price: string | null; amount_due: string | null; final_price_visible: boolean; work_agreement_approved: boolean}
  payment: {due: string; paid: string; overpayment?: string; remaining: string; reconciled: boolean; history: Array<{id: number; amount: string; method: string; comment: string; received_at: string}> | null} | null
  parts: Array<{name: string; quantity: number}>
  manual_parts: Array<{name: string; cost: string}>
  can_record_manual_parts: boolean
  parts_api_url: string | null
  history: Array<{type: string; description: string; old_value: string; new_value: string; created_at: string; workflow_from_name: string | null; workflow_to_name: string | null; author: string | null}>
  actions: {
    issue: {can_open: boolean; can_issue: boolean; token: string | null; due: string | null; paid: string | null; remaining: string | null; final_confirmed: boolean; reconciled: boolean; performer_assigned: boolean; url: string | null}
    agreed_price: {can_change: boolean; blocked_reason: string; expected_price: string | null; token: string | null; url: string | null}
    final_price: {can_confirm: boolean; advance_agreed: string | null; expected_agreed: string | null; token: string | null; url: string | null; completion_url: string | null}
    payment: {can_accept: boolean; token: string | null; methods: Array<{value: string; label: string}>; url: string | null}
    work_add: {can_add: boolean; blocked_reason: string | null; url: string; token: string | null; templates: Array<{id: number; name: string; default_price: string}>}
    work_log: {can_view: boolean; can_add: boolean; url: string | null}
    status: {can_change: boolean; allowed: Array<{value: string; label: string; workflow_status_id?: string}>; completion: {unfinished_tasks: string[]; warnings: string[]; has_work: boolean; has_final_price: boolean; saved_result: string; can_direct: boolean; blocked_reason: string}; url: string}
    assignment: {can_change: boolean; current_employee_id: number | null; options: Array<{label: string; employee_id: number}>; url: string}
  }
  annulled?: boolean; annul_url?: string | null; django_url: string | null
}

export type RepairTaskRow = {
  id: number; title: string; plan_description: string; executor_id: number | null
  is_required: boolean; state: 'planned' | 'in_progress' | 'done' | 'canceled'
  result_kind: 'work_done' | 'no_repair_needed' | null; revision: number
  price_item_id: number | null; action_url: string; part_usage_ids: number[]
  results: Array<{id: number; description: string; author: string; created_at: string}>
}
export type RepairTaskList = {
  items: RepairTaskRow[]; ready_warnings: string[]
  executors: Array<{employee_id: number; name: string}>
  price_items: Array<{id: number; name: string; total: string}>
  installed_parts: Array<{id: number; name: string}>
}
export type RepairWorkAgreement = {
  state: 'approved' | 'pending' | 'unapproved'; scope_hash: string; scope_error: string | null
  scope: Array<{task_id: number; title: string; plan_description: string; is_required: boolean; price_name: string | null; line_total: string}>
  approved_scope: Array<{task_id: number; title: string; plan_description: string; is_required: boolean; price_name: string | null; line_total: string}>
  current_agreed_price: string; approved_version: number | null; approved_amount: string | null; approved_at: string | null
}
export async function loadRepairTasks(url: string, signal: AbortSignal): Promise<RepairTaskList> { return getJson<RepairTaskList>(url, signal) }
export async function loadRepairAgreement(url: string, signal: AbortSignal): Promise<RepairWorkAgreement> { return getJson<RepairWorkAgreement>(url, signal) }
export async function postRepairTask(url: string, fields: Record<string, string>, csrfToken: string): Promise<void> {
  let response: Response
  try { response = await fetch(url, {method: 'POST', credentials: 'same-origin', headers: {'Content-Type': 'application/x-www-form-urlencoded', Accept: 'application/json', 'X-CSRFToken': csrfToken}, body: new URLSearchParams(fields)}) }
  catch { throw new Error('Ответ сервера не получен. Повторите действие с теми же данными и ключом.') }
  const data = await response.json().catch(() => null) as {error?: string} | null
  if (!response.ok) throw new Error(data?.error || 'Не удалось сохранить действие с работой.')
}

export type WorkInput = {template_id: string; name: string; quantity: string; unit_price: string; comment: string; token: string}
export type OrderParts = {can_manage: boolean; blocked_reason: string; finance: {revenue: string; part_cost: string; repair_margin: string} | null; items: Array<{id: number; item_id: number; code: string; name: string; status: string; installed_at: string; removed_at: string | null}>}
export type AvailablePart = {id: number; code: string; name: string; brand: string; device_model: string; catalog_id: number; available_quantity: number}
export async function loadOrderParts(url: string, signal: AbortSignal): Promise<OrderParts> { return getJson<OrderParts>(url, signal) }
export async function loadAvailableParts(url: string, signal: AbortSignal): Promise<{items: AvailablePart[]}> { return getJson<{items: AvailablePart[]}>(url, signal) }
export async function postPartAction(url: string, csrfToken: string, itemId?: number): Promise<void> {
  let response: Response
  try {
    response = await fetch(url, {method: 'POST', credentials: 'same-origin',
      headers: {'Content-Type': 'application/x-www-form-urlencoded', Accept: 'application/json', 'X-CSRFToken': csrfToken},
      body: new URLSearchParams(itemId === undefined ? {} : {item_id: String(itemId)})})
  } catch { throw new Error('Нет соединения с сервером. Обновите карточку перед повтором операции.') }
  if (response.redirected || response.status === 401) throw new Error('Сессия завершилась. Войдите повторно.')
  if (response.status === 403) throw new Error('Недостаточно прав или истекла защита формы.')
  if (response.status === 404) throw new Error('Заказ или деталь не найдены либо недоступны.')
  if (response.status === 400 || response.status === 409) {
    const data = await response.json().catch(() => null) as {error?: string} | null
    throw new Error(data?.error || 'Операция не выполнена. Обновите карточку.')
  }
  if (!response.ok) throw new Error('Не удалось выполнить складскую операцию.')
}
export type IntakeOptions = {
  prefill?: Record<string, string>
  timezone: string; token: string; work_policy_version: number; new_repair_enabled: boolean
  device_types: Array<{name: string}>
  brands: Array<{id: number; name: string}>
  device_models: Array<{brand_id: number; name: string}>
  issue_hints: Array<{id: number; name: string; text: string}>
  warranty_terms: Array<{days: number; label: string}>
  default_warranty_days: number | null
  assignees: Array<{id: number; label: string}>
  order_types: Array<{value: string; label: string}>
  react_orders_url: string
}
export type IntakeClient = {id: number; name: string; phone: string}
export type IntakeDevice = {id: number; label: string; device_type: string; brand: string; model: string; imei: string; serial_number: string}
export type IntakeDevices = {devices: IntakeDevice[]; page: number; has_next: boolean}
export class IntakeValidationError extends Error {
  constructor(public readonly fields: Record<string, string[]>) {
    super(Object.values(fields).flat().join(' ') || 'Проверьте поля заказа.')
  }
}
export type WorkApiError = {error?: string; errors?: Record<string, string[]>}
export class WorkValidationError extends Error {
  constructor(public readonly fields: Record<string, string[]>) {
    super(Object.values(fields).flat().join(' ') || 'Проверьте поля работы.')
  }
}
export type RepairOrders = {
  can_quick_create?: boolean
  timezone: string
  filters: {q: string; status: string; view: 'all' | 'accepted' | 'working' | 'ready' | 'issued' | 'annulled'; assignee: string; sort: 'newest' | 'oldest'}
  statuses: Array<{value: string; label: string}>
  assignees: Array<{id: number; name: string}>
  pagination: {page: number; page_size: number; total: number; total_pages: number; has_next: boolean; has_previous: boolean}
  can_create: boolean
  orders: RepairOrderRow[]
}

export type RepairClients = {
  query: string; timezone: string
  pagination: RepairOrders['pagination']
  clients: Array<{id: number; name: string; phone: string; repairs_count: number; last_visit: string | null; react_url: string}>
}
export type RepairService = {id: number; name: string; default_price: string; description: string; is_active: boolean; sort_order: number}
export type RepairServices = {
  query: string; sort: 'default' | 'name' | 'price_asc' | 'price_desc' | 'newest'
  pagination: RepairOrders['pagination']; services: RepairService[]
}
export type StockPagination = RepairOrders['pagination']
export type StockOrderLink = {number: string; react_url: string} | null
export type RepairStock = {
  query: string; sort: 'newest' | 'oldest' | 'name' | 'received'
  availability: 'available' | 'unavailable' | 'all'
  counts: {available: number; unavailable: number}; can_see_cost: boolean
  can_receive_stock: boolean; can_return_to_supplier: boolean; can_view_suppliers: boolean
  pagination: StockPagination
  items: Array<{id: number; code: string; part: string; brand: string; device_model: string
    receipt_id: number; supplier: string; received_at: string; status: string; status_label: string
    available: boolean; order: StockOrderLink; unit_cost?: string}>
}
export type RepairStockSuppliers = {
  query: string; pagination: StockPagination
  suppliers: Array<{id: number; name: string; contact_person: string; phone: string; is_active: boolean; react_url: string
    settlement?: {summary: SupplierSummary; balance: RepairSupplierDetail['balance']; has_activity: boolean}}>
}
export type SupplierSummary = {
  opening: string; received: string; quantity: number; paid: string; returns: string
  warranty_adjustments: string; adjustments: string; credits_total: string; closing: string; current: string
}
export type RepairSupplierDetail = {
  supplier: {id: number; name: string; contact_person: string; phone: string; messenger: string; comment: string; is_active: boolean}
  summary: SupplierSummary
  balance: {kind: 'debt' | 'advance' | 'settled'; amount: string}
  can_correct_payments: boolean
}
export type SupplierFields = {name: string; contact_person: string; phone: string; messenger: string; comment: string; is_active: boolean}
export type RepairSupplier = RepairSupplierDetail['supplier'] & {react_url: string}
export class SupplierValidationError extends Error {
  constructor(public readonly fields: Record<string, string[]>) {
    super(Object.values(fields).flat().join(' ') || 'Проверьте поля поставщика.')
  }
}
export type SupplierLedgerRow = {
  date: string; type: string; label: string; document: string; description: string; device_model: string
  quantity: number | null; unit_price: string | null; debit: string; return_amount: string
  payment: string; adjustment: string; credit_category: string; comment: string; balance: string
  source_payment_id: number | null; original_payment_date: string | null; effective_amount: string | null
}
export type SupplierPaymentCorrectionOptions = {
  payment_id: number; original_date: string; original_amount: string; effective_amount: string; token: string
}
export type SupplierPaymentCorrectionFields = {expected_amount: string; signed_delta: string; reason: string}
export class SupplierPaymentCorrectionValidationError extends Error {
  constructor(public readonly fields: Record<string, string[]>) {
    super(Object.values(fields).flat().join(' ') || 'Проверьте данные исправления.')
  }
}
export class SupplierPaymentCorrectionNetworkError extends Error {}
export type RepairSupplierHistory = {
  filters: {q: string; type: string; from: string; to: string}
  summary: SupplierSummary; pagination: StockPagination; entries: SupplierLedgerRow[]
}
export type SupplierPaymentOptions = {
  token: string; date: string; payment_method: string
  methods: Array<{value: string; label: string}>
}
export type SupplierPaymentFields = {date: string; amount: string; payment_method: string; comment: string}
export class SupplierPaymentValidationError extends Error {
  constructor(public readonly fields: Record<string, string[]>) {
    super(Object.values(fields).flat().join(' ') || 'Проверьте данные оплаты.')
  }
}
export class SupplierPaymentNetworkError extends Error {}
export type RepairStockHistory = {
  kind: 'receipts' | 'usages' | 'returns'; query: string; pagination: StockPagination; can_see_cost: boolean
  entries: Array<{id?: number; date: string; part: string; supplier?: string; quantity?: number; code?: string
    correction_kind?: 'original' | 'replacement' | null
    status?: string; status_label?: string; removed_at?: string | null; order?: StockOrderLink; unit_cost?: string}>
}
export type ReceiptOptions = {token: string; date: string; suppliers: Array<{id: number; name: string}>; has_more: boolean}
export type SupplierReturnAvailable = {
  items: Array<{id: number; code: string; part: string; supplier: string; supplier_id: number; api_url: string}>
  pagination: {page: number; total_pages: number; total: number; has_next: boolean}
}
export type SupplierReturnOptions = {
  token: string; date: string
  item: {id: number; code: string; part: string; supplier: string; supplier_id: number}
}
export type SupplierReturnFields = {date: string; reason: string}
export class SupplierReturnValidationError extends Error {
  constructor(public readonly fields: Record<string, string[]>) {
    super(Object.values(fields).flat().join(' ') || 'Проверьте поля возврата.')
  }
}
export class SupplierReturnNetworkError extends Error {}
export type ReceiptFields = {supplier: string; part_name: string; quantity: string; unit_cost: string; date: string; order_number: string; warranty_days: string; comment: string}
export class ReceiptValidationError extends Error {
  constructor(public readonly fields: Record<string, string[]>) {
    super(Object.values(fields).flat().join(' ') || 'Проверьте поля поступления.')
  }
}
export type ServiceFields = {name: string; default_price: string; description: string; is_active: boolean; sort_order: string}
export class ServiceValidationError extends Error {
  constructor(public readonly fields: Record<string, string[]>) {
    super(Object.values(fields).flat().join(' ') || 'Проверьте поля услуги.')
  }
}
export type RepairClientDetail = {
  id: number; name: string; phone: string; additional_phone: string; email: string; source: string; city: string; note: string; timezone: string
  devices: Array<{id: number; name: string; device_type: string; serial_number: string}>
  pagination: RepairOrders['pagination']
  orders: Array<{id: number; number: string; device: string; issue_description: string; status: string; status_label: string; accepted_at: string; react_url: string}>
}
export type ClientFields = {name: string; phone: string; additional_phone: string; email: string; source: string; city: string; note: string}
export class ClientValidationError extends Error {
  constructor(public readonly fields: Record<string, string[]>) {
    super(Object.values(fields).flat().join(' ') || 'Проверьте данные клиента.')
  }
}

async function getJson<T>(url: string, signal: AbortSignal, notFound = 'Мастерская не найдена.'): Promise<T> {
  let response: Response
  try {
    response = await fetch(url, {
      method: 'GET', credentials: 'same-origin', signal,
      headers: {Accept: 'application/json'},
    })
  } catch (error) {
    if (signal.aborted) throw error
    throw new Error('Нет соединения с сервером. Проверьте сеть и повторите попытку.')
  }
  if (response.redirected || response.status === 401) throw new Error('Сессия завершилась. Войдите в аккаунт повторно.')
  if (response.status === 403) throw new Error('У вас нет доступа к данным этой мастерской.')
  if (response.status === 404) throw new Error(notFound)
  if (response.status === 409) {
    const detail = await response.json().catch(() => null) as {error?: string} | null
    throw new Error(detail?.error || 'Расчёт требует сверки периодов.')
  }
  if (response.status === 400) {
    const detail = await response.json().catch(() => null) as {error?: string} | null
    throw new Error(detail?.error || 'Проверьте параметры поиска.')
  }
  if (!response.ok || !response.headers.get('content-type')?.includes('application/json')) {
    throw new Error('Не удалось загрузить данные. Повторите попытку позже.')
  }
  return response.json() as Promise<T>
}

export async function loadContext(url: string, signal: AbortSignal): Promise<RepairContext> {
  return getJson<RepairContext>(url, signal)
}

type AnalyticsCount = {name: string; count: number}

export type RepairAnalytics = {
  period: {preset: string; from: string; to: string}
  accepted: number
  issued: number
  canceled: number
  warranty: number
  average_check: string | null
  commercial_count: number
  finance: RepairFinanceOverview['summary']
  repairs: RepairFinanceOverview['repairs']
  masters: Array<{id: number; name: string; issued: number; planned_minutes: number; ready_average: string; warranty: number; salary: string}>
  status_durations: Array<{code: string; label: string; duration: string; samples: number; hours: number}>
  history_sample: number
  stock: {stock_count: number; stock_value: string; purchased: string; open_warranties: number}
  suppliers: Array<{name: string; receipts: number; parts: number; purchased: string; warranties: number}>
  trend: Array<{label: string; revenue: number; result: number}>
  speed: {ready_average: string; ready_median: string; issue_average: string; ready_count: number}
  appointments: {total: number; converted: number; no_show: number; canceled: number; conversion: number}
  active: number
  attention_count: number
  statuses: Array<{value: string; label: string; count: number}>
  flow: Array<{label: string; accepted: number; issued: number}>
  devices: AnalyticsCount[]
  works: AnalyticsCount[]
  attention: Array<{number: string; device: string; status: string; age: string; url: string}>
  report_url: string
  export_url: string
}

export function loadAnalytics(url: string, query: string, signal: AbortSignal) {
  return getJson<RepairAnalytics>(`${url}${query}`, signal)
}


export async function loadDashboard(url: string, signal: AbortSignal): Promise<RepairDashboard> {
  return getJson<RepairDashboard>(url, signal)
}

export async function loadFinanceOverview(url: string, signal: AbortSignal): Promise<RepairFinanceOverview> {
  return getJson<RepairFinanceOverview>(url, signal)
}

export async function loadOrders(url: string, signal: AbortSignal): Promise<RepairOrders> {
  return getJson<RepairOrders>(url, signal)
}

export async function loadClients(url: string, signal: AbortSignal): Promise<RepairClients> {
  return getJson<RepairClients>(url, signal)
}

export async function loadServices(url: string, signal: AbortSignal): Promise<RepairServices> {
  return getJson<RepairServices>(url, signal)
}

export async function loadStock(url: string, signal: AbortSignal): Promise<RepairStock> {
  return getJson<RepairStock>(url, signal)
}

export async function loadStockSuppliers(url: string, signal: AbortSignal): Promise<RepairStockSuppliers> {
  return getJson<RepairStockSuppliers>(url, signal)
}

export async function loadSupplierDetail(url: string, signal: AbortSignal): Promise<RepairSupplierDetail> {
  return getJson<RepairSupplierDetail>(url, signal, 'Поставщик не найден.')
}

export async function loadSupplierHistory(url: string, signal: AbortSignal): Promise<RepairSupplierHistory> {
  return getJson<RepairSupplierHistory>(url, signal, 'Поставщик не найден.')
}

export async function loadSupplierPaymentCorrectionOptions(url: string, signal: AbortSignal): Promise<SupplierPaymentCorrectionOptions> {
  return getJson<SupplierPaymentCorrectionOptions>(url, signal, 'Оплата не найдена.')
}

export async function createSupplierPaymentCorrection(url: string, fields: SupplierPaymentCorrectionFields, token: string, csrfToken: string): Promise<{correction: {id: number; effective_amount: string}; created: boolean}> {
  let response: Response
  try {
    response = await fetch(url, {method: 'POST', credentials: 'same-origin',
      headers: {'Content-Type': 'application/x-www-form-urlencoded', Accept: 'application/json', 'X-CSRFToken': csrfToken},
      body: new URLSearchParams({...fields, token})})
  } catch {
    throw new SupplierPaymentCorrectionNetworkError('Ответ сервера не получен. Повторите тот же запрос с прежним ключом.')
  }
  if (response.redirected || response.status === 401) throw new Error('Сессия завершилась. Войдите повторно.')
  if (response.status === 403) throw new Error('Исправление доступно только владельцу мастерской.')
  if (response.status === 404) throw new Error('Оплата или мастерская не найдена.')
  if (response.status === 400) {
    const data = await response.json().catch(() => null) as {error?: string; errors?: Record<string, string[]>} | null
    if (data?.errors) throw new SupplierPaymentCorrectionValidationError(data.errors)
    throw new Error(data?.error || 'Проверьте данные исправления.')
  }
  if (response.status === 409) {
    const data = await response.json().catch(() => null) as {error?: string} | null
    throw new Error(data?.error || 'Учтённая сумма изменилась. Закройте форму и откройте её снова.')
  }
  if (!response.ok || !response.headers.get('content-type')?.includes('application/json')) {
    throw new SupplierPaymentCorrectionNetworkError('Ответ сервера не подтверждён. Повторите тот же запрос с прежним ключом.')
  }
  return response.json() as Promise<{correction: {id: number; effective_amount: string}; created: boolean}>
}

export async function loadSupplierPaymentOptions(url: string, signal: AbortSignal): Promise<SupplierPaymentOptions> {
  return getJson<SupplierPaymentOptions>(url, signal, 'Поставщик не найден.')
}

export async function createSupplierPayment(url: string, fields: SupplierPaymentFields, token: string, csrfToken: string): Promise<{payment: {id: number; date: string; amount: string; payment_method: string}; created: boolean}> {
  let response: Response
  try {
    response = await fetch(url, {method: 'POST', credentials: 'same-origin',
      headers: {'Content-Type': 'application/x-www-form-urlencoded', Accept: 'application/json', 'X-CSRFToken': csrfToken},
      body: new URLSearchParams({...fields, token})})
  } catch {
    throw new SupplierPaymentNetworkError('Ответ сервера не получен. Проверьте результат или повторите ту же оплату с прежним ключом.')
  }
  if (response.redirected || response.status === 401) throw new Error('Сессия завершилась. Войдите повторно.')
  if (response.status === 403) throw new Error('Недостаточно прав или истекла защита формы.')
  if (response.status === 404) throw new Error('Поставщик или мастерская не найдены.')
  if (response.status === 400) {
    const data = await response.json().catch(() => null) as {error?: string; errors?: Record<string, string[]>} | null
    if (data?.errors) throw new SupplierPaymentValidationError(data.errors)
    throw new Error(data?.error || 'Проверьте данные оплаты.')
  }
  if (response.status === 409) {
    const data = await response.json().catch(() => null) as {error?: string} | null
    throw new Error(data?.error || 'Ключ операции уже использован.')
  }
  if (!response.ok || !response.headers.get('content-type')?.includes('application/json')) throw new SupplierPaymentNetworkError('Ответ сервера не подтверждён. Повторите ту же оплату с прежним ключом.')
  return response.json() as Promise<{payment: {id: number; date: string; amount: string; payment_method: string}; created: boolean}>
}

export async function loadSupplierCreateToken(url: string, signal: AbortSignal): Promise<string> {
  const data = await getJson<{token: string}>(url, signal)
  return data.token
}

export async function saveRepairSupplier(url: string, fields: SupplierFields, csrfToken: string, token?: string): Promise<{supplier: RepairSupplier; created?: boolean}> {
  let response: Response
  try {
    response = await fetch(url, {method: 'POST', credentials: 'same-origin',
      headers: {'Content-Type': 'application/x-www-form-urlencoded', Accept: 'application/json', 'X-CSRFToken': csrfToken},
      body: new URLSearchParams({name: fields.name, contact_person: fields.contact_person, phone: fields.phone,
        messenger: fields.messenger, comment: fields.comment,
        ...(fields.is_active ? {is_active: 'on'} : {}), ...(token ? {token} : {})})})
  } catch { throw new Error('Нет соединения с сервером. Повторите отправку: тот же ключ не создаст второго поставщика.') }
  if (response.redirected || response.status === 401) throw new Error('Сессия завершилась. Войдите повторно.')
  if (response.status === 403) throw new Error('Недостаточно прав или истекла защита формы.')
  if (response.status === 404) throw new Error('Поставщик или мастерская не найдены.')
  if (response.status === 400) {
    const data = await response.json().catch(() => null) as {error?: string; errors?: Record<string, string[]>} | null
    if (data?.errors) throw new SupplierValidationError(data.errors)
    throw new Error(data?.error || 'Проверьте поля поставщика.')
  }
  if (response.status === 409) {
    const data = await response.json().catch(() => null) as {error?: string} | null
    throw new Error(data?.error || 'Ключ операции уже использован для других данных.')
  }
  if (!response.ok || !response.headers.get('content-type')?.includes('application/json')) throw new Error('Не удалось сохранить поставщика.')
  return response.json()
}

export async function loadStockHistory(url: string, signal: AbortSignal): Promise<RepairStockHistory> {
  return getJson<RepairStockHistory>(url, signal)
}

export async function loadSupplierReturnAvailable(url: string, signal: AbortSignal): Promise<SupplierReturnAvailable> {
  return getJson<SupplierReturnAvailable>(url, signal)
}

export async function loadSupplierReturnOptions(url: string, signal: AbortSignal): Promise<SupplierReturnOptions> {
  return getJson<SupplierReturnOptions>(url, signal)
}

export async function createPhysicalSupplierReturn(url: string, fields: SupplierReturnFields, supplierId: number,
  token: string, csrfToken: string): Promise<{created: boolean; return: {id: number; item_id: number; status: string; date: string; reason: string}}> {
  let response: Response
  try {
    response = await fetch(url, {method: 'POST', credentials: 'same-origin',
      headers: {'Content-Type': 'application/x-www-form-urlencoded', Accept: 'application/json', 'X-CSRFToken': csrfToken},
      body: new URLSearchParams({token, supplier_id: String(supplierId), date: fields.date, reason: fields.reason})})
  } catch {
    throw new SupplierReturnNetworkError('Соединение прервалось. Повторите отправку с теми же данными: второй возврат не создастся.')
  }
  if (response.redirected || response.status === 401) throw new Error('Сессия завершилась. Войдите повторно.')
  if (response.status === 403) throw new Error('Недостаточно прав или истекла защита формы.')
  const detail = await response.json().catch(() => null) as {errors?: Record<string, string[]>; error?: string} | null
  if (response.status === 400 && detail?.errors) throw new SupplierReturnValidationError(detail.errors)
  if (!response.ok) throw new Error(detail?.error || 'Не удалось оформить возврат поставщику.')
  return detail as {created: boolean; return: {id: number; item_id: number; status: string; date: string; reason: string}}
}

export async function loadReceiptOptions(url: string, signal: AbortSignal): Promise<ReceiptOptions> {
  return getJson<ReceiptOptions>(url, signal)
}

export async function createStockReceipt(url: string, fields: ReceiptFields, token: string, csrfToken: string): Promise<{receipt: {id: number; part: string; quantity: number}; created: boolean}> {
  let response: Response
  try {
    response = await fetch(url, {
      method: 'POST', credentials: 'same-origin',
      headers: {'Content-Type': 'application/x-www-form-urlencoded', Accept: 'application/json', 'X-CSRFToken': csrfToken},
      body: new URLSearchParams({...fields, token}),
    })
  } catch {
    throw new Error('Нет соединения с сервером. Повторите отправку: тот же ключ не создаст второе поступление.')
  }
  if (response.redirected || response.status === 401) throw new Error('Сессия завершилась. Войдите повторно.')
  if (response.status === 403) throw new Error('Недостаточно прав или истекла защита формы.')
  if (response.status === 404) throw new Error('Мастерская или поставщик не найдены.')
  if (response.status === 400) {
    const detail = await response.json().catch(() => null) as {errors?: Record<string, string[]>; error?: string} | null
    if (detail?.errors) throw new ReceiptValidationError(detail.errors)
    throw new Error(detail?.error || 'Проверьте поля поступления.')
  }
  if (response.status === 409) {
    const detail = await response.json().catch(() => null) as {error?: string} | null
    throw new Error(detail?.error || 'Ключ уже использован для другого поступления.')
  }
  if (!response.ok || !response.headers.get('content-type')?.includes('application/json')) throw new Error('Не удалось сохранить поступление.')
  return response.json()
}

export async function loadServiceCreateToken(url: string, signal: AbortSignal): Promise<string> {
  const data = await getJson<{token: string}>(url, signal)
  return data.token
}

export async function saveRepairService(url: string, fields: ServiceFields, csrfToken: string, token?: string): Promise<{service: RepairService; created?: boolean}> {
  let response: Response
  try {
    response = await fetch(url, {
      method: 'POST', credentials: 'same-origin',
      headers: {'Content-Type': 'application/x-www-form-urlencoded', Accept: 'application/json', 'X-CSRFToken': csrfToken},
      body: new URLSearchParams({name: fields.name, default_price: fields.default_price,
        description: fields.description, is_active: fields.is_active ? 'on' : '',
        sort_order: fields.sort_order, ...(token ? {token} : {})}),
    })
  } catch {
    throw new Error('Нет соединения с сервером. Повторите отправку: тот же ключ не создаст вторую услугу.')
  }
  if (response.redirected || response.status === 401) throw new Error('Сессия завершилась. Войдите повторно.')
  if (response.status === 403) throw new Error('Недостаточно прав или истекла защита формы. Обновите страницу.')
  if (response.status === 404) throw new Error('Услуга или мастерская не найдены.')
  if (response.status === 400) {
    const detail = await response.json().catch(() => null) as {errors?: Record<string, string[]>; error?: string} | null
    if (detail?.errors) throw new ServiceValidationError(detail.errors)
    throw new Error(detail?.error || 'Проверьте поля формы.')
  }
  if (response.status === 409) {
    const detail = await response.json().catch(() => null) as {error?: string} | null
    throw new Error(detail?.error || 'Ключ операции уже использован для других данных.')
  }
  if (!response.ok || !response.headers.get('content-type')?.includes('application/json')) throw new Error('Не удалось сохранить услугу.')
  return response.json()
}

export async function loadClientDetail(url: string, signal: AbortSignal): Promise<RepairClientDetail> {
  return getJson<RepairClientDetail>(url, signal, 'Клиент не найден или недоступен.')
}

export async function loadClientCreateToken(url: string, signal: AbortSignal): Promise<string> {
  const data = await getJson<{token: string}>(url, signal)
  return data.token
}

export async function saveRepairClient(url: string, fields: ClientFields, csrfToken: string, token?: string): Promise<{id: number; name: string; phone: string; react_url: string; created?: boolean}> {
  let response: Response
  try {
    response = await fetch(url, {
      method: 'POST', credentials: 'same-origin',
      headers: {'Content-Type': 'application/x-www-form-urlencoded', Accept: 'application/json', 'X-CSRFToken': csrfToken},
      body: new URLSearchParams(token ? {...fields, token} : fields),
    })
  } catch {
    throw new Error('Нет соединения с сервером. Повторите отправку: тот же ключ не создаст второго клиента.')
  }
  if (response.redirected || response.status === 401) throw new Error('Сессия завершилась. Войдите повторно.')
  if (response.status === 403) throw new Error('Недостаточно прав или истекла защита формы. Обновите страницу.')
  if (response.status === 404) throw new Error('Клиент или мастерская не найдены.')
  if (response.status === 400) {
    const detail = await response.json().catch(() => null) as {errors?: Record<string, string[]>; error?: string} | null
    if (detail?.errors) throw new ClientValidationError(detail.errors)
    throw new Error(detail?.error || 'Проверьте поля формы.')
  }
  if (response.status === 409) {
    const detail = await response.json().catch(() => null) as {error?: string} | null
    throw new Error(detail?.error || 'Ключ операции уже использован для других данных.')
  }
  if (!response.ok || !response.headers.get('content-type')?.includes('application/json')) {
    throw new Error('Не удалось сохранить клиента. Повторите попытку позже.')
  }
  return response.json()
}

export async function loadOrderDetail(url: string, signal: AbortSignal): Promise<RepairOrderDetail> {
  return getJson<RepairOrderDetail>(url, signal, 'Заказ не найден или недоступен.')
}

export async function loadIntakeOptions(url: string, signal: AbortSignal): Promise<IntakeOptions> {
  return getJson<IntakeOptions>(url, signal)
}

export async function searchIntakeClients(url: string, query: string, signal: AbortSignal): Promise<IntakeClient[]> {
  const target = new URL('clients/', new URL(url, window.location.origin))
  target.searchParams.set('q', query)
  const data = await getJson<{clients: IntakeClient[]}>(target.toString(), signal)
  return data.clients
}

export async function loadIntakeDevices(url: string, clientId: number, page: number, signal: AbortSignal): Promise<IntakeDevices> {
  const target = new URL(`clients/${clientId}/devices/`, new URL(url, window.location.origin))
  target.searchParams.set('page', String(page))
  return getJson<IntakeDevices>(target.toString(), signal, 'Клиент не найден или недоступен.')
}

type IntakeOrderResult = {
  id: number
  number: string
  created: boolean
  react_url: string
  receipt_print_url: string | null
}

export async function createIntakeOrder(url: string, fields: Record<string, string>, csrfToken: string, createUrl?: string): Promise<IntakeOrderResult> {
  let response: Response
  try {
    response = await fetch(createUrl || new URL('orders/', new URL(url, window.location.origin)), {
      method: 'POST', credentials: 'same-origin',
      headers: {'Content-Type': 'application/x-www-form-urlencoded', Accept: 'application/json', 'X-CSRFToken': csrfToken},
      body: new URLSearchParams(fields),
    })
  } catch {
    throw new Error('Нет соединения с сервером. Проверьте сеть и повторите попытку. Повторная отправка с тем же ключом не создаст второй заказ.')
  }
  if (response.redirected || response.status === 401) throw new Error('Сессия завершилась. Войдите в аккаунт повторно.')
  if (response.status === 403) throw new Error('Приём заказа запрещён или истекла защита формы. Обновите страницу.')
  if (response.status === 404) throw new Error('Мастерская или выбранные данные больше не доступны.')
  if (response.status === 400 || response.status === 503) {
    const detail = await response.json().catch(() => null) as {errors?: Record<string, string[]>; error?: string} | null
    if (detail?.errors) throw new IntakeValidationError(detail.errors)
    throw new Error(detail?.error || 'Проверьте данные заказа.')
  }
  if (!response.ok || !response.headers.get('content-type')?.includes('application/json')) {
    throw new Error('Не удалось создать заказ. Повторите попытку позже.')
  }
  return response.json() as Promise<IntakeOrderResult>
}

export async function postOrderAction(url: string, field: 'status' | 'employee_id', value: string, csrfToken: string, extra: Record<string, string> = {}): Promise<{changed: boolean}> {
  let response: Response
  try {
    response = await fetch(url, {
      method: 'POST', credentials: 'same-origin',
      headers: {'Content-Type': 'application/x-www-form-urlencoded', Accept: 'application/json', 'X-CSRFToken': csrfToken},
      body: new URLSearchParams({[field]: value, ...extra}),
    })
  } catch {
    throw new Error('Нет соединения с сервером. Проверьте сеть и повторите попытку.')
  }
  if (response.redirected || response.status === 401) throw new Error('Сессия завершилась. Войдите в аккаунт повторно.')
  if (response.status === 403) throw new Error('Действие запрещено или сессия защиты формы истекла. Обновите страницу.')
  if (response.status === 404) throw new Error('Заказ не найден или недоступен.')
  if (response.status === 400) {
    const detail = await response.json().catch(() => null) as {error?: string} | null
    throw new Error(detail?.error || 'Проверьте выбранное значение.')
  }
  if (!response.ok || !response.headers.get('content-type')?.includes('application/json')) {
    throw new Error('Не удалось сохранить изменение. Повторите попытку позже.')
  }
  return response.json() as Promise<{changed: boolean}>
}

export class OrderFinanceValidationError extends Error {}
export async function postOrderFinance(url: string, fields: Record<string, string>, csrfToken: string): Promise<{changed?: boolean; created?: boolean}> {
  let response: Response
  try {
    response = await fetch(url, {method: 'POST', credentials: 'same-origin',
      headers: {'Content-Type': 'application/x-www-form-urlencoded', Accept: 'application/json', 'X-CSRFToken': csrfToken},
      body: new URLSearchParams(fields)})
  } catch { throw new Error('Нет соединения с сервером. Повторная отправка с тем же ключом не выполнит операцию дважды.') }
  if (response.redirected || response.status === 401) throw new Error('Сессия завершилась. Войдите повторно.')
  if (response.status === 403) throw new Error('Действие запрещено или истекла защита формы.')
  if (response.status === 404) throw new Error('Заказ не найден или недоступен.')
  if (response.status === 400 || response.status === 409) {
    const detail = await response.json().catch(() => null) as {error?: string} | null
    throw new OrderFinanceValidationError(detail?.error || 'Проверьте данные и обновите карточку.')
  }
  if (!response.ok || !response.headers.get('content-type')?.includes('application/json')) throw new Error('Не удалось сохранить операцию.')
  return response.json() as Promise<{changed?: boolean; created?: boolean}>
}

export async function postOrderWork(url: string, input: WorkInput | Omit<WorkInput, 'template_id'> | {token: string}, csrfToken: string): Promise<{id: number; changed: boolean}> {
  let response: Response
  try {
    response = await fetch(url, {
      method: 'POST', credentials: 'same-origin',
      headers: {'Content-Type': 'application/x-www-form-urlencoded', Accept: 'application/json', 'X-CSRFToken': csrfToken},
      body: new URLSearchParams(input),
    })
  } catch {
    throw new Error('Нет соединения с сервером. Проверьте сеть и повторите попытку.')
  }
  if (response.redirected || response.status === 401) throw new Error('Сессия завершилась. Войдите в аккаунт повторно.')
  if (response.status === 403) throw new Error('Действие с работой запрещено или сессия защиты формы истекла. Обновите страницу.')
  if (response.status === 404) throw new Error('Заказ или работа не найдены или недоступны.')
  if (response.status === 400 || response.status === 409) {
    const detail = await response.json().catch(() => null) as WorkApiError | null
    if (detail?.errors) throw new WorkValidationError(detail.errors)
    throw new Error(detail?.error || 'Проверьте параметры работы.')
  }
  if (!response.ok || !response.headers.get('content-type')?.includes('application/json')) {
    throw new Error('Не удалось сохранить работу. Повторите попытку позже.')
  }
  return response.json() as Promise<{id: number; changed: boolean}>
}
