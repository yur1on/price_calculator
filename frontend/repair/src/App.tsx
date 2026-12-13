import {useEffect, useRef, useState, type MouseEvent} from 'react'
import {
  Boxes, BriefcaseBusiness, CalendarDays, Gauge,
  ChartNoAxesCombined, ClipboardList, CreditCard, House, Menu, Settings,
  Truck, Users, Wallet, Wrench, X,
} from 'lucide-react'
import {loadContext, type RepairContext, type Section} from './api'
import OrdersPage from './OrdersPage'
import PlanningPage from './PlanningPage'
import RepairOrderWorkspace from './RepairOrderWorkspace'
import ExperimentalRepairWorkspace from './ExperimentalRepairWorkspace'
import OrderNewPage from './OrderNewPage'
import ClientsPage from './ClientsPage'
import ClientDetailPage from './ClientDetailPage'
import ServicesPage from './ServicesPage'
import StockPage from './StockPage'
import SuppliersPage from './SuppliersPage'
import AnalyticsPage from './AnalyticsPage'
import FinancePage from './FinancePage'
import FinanceEntriesPage from './FinanceEntriesPage'
import PayrollPage from './PayrollPage'
import MySalaryPage from './MySalaryPage'
import EmployeesPage from './EmployeesPage'
import SettingsPage from './SettingsPage'
import DistributedExpensePage from './DistributedExpensePage'

type Props = {
  newRepair: boolean; newWorksUrl: string; newAvailableUrl: string; newFinishUrl: string; newAdvanceUrl: string
  page: 'appointments' | 'capacity' | 'orders' | 'order_detail' | 'order_new' | 'clients' | 'client_detail' | 'services' | 'stock' | 'suppliers' | 'supplier_detail' | 'analytics' | 'finance' | 'payroll' | 'distributed' | 'my_salary' | 'employees' | 'settings'; apiUrl: string; dashboardUrl: string; ordersApiUrl: string; orderDetailApiUrl: string; clientsApiUrl: string; clientDetailApiUrl: string; clientCreateTokenUrl: string; servicesApiUrl: string; serviceCreateTokenUrl: string; stockApiUrl: string; stockSuppliersApiUrl: string; stockHistoryApiUrl: string; stockReturnAvailableUrl: string; stockReturnEnabled: boolean; supplierDetailApiUrl: string; supplierHistoryApiUrl: string; supplierPaymentOptionsUrl: string; supplierPaymentCreateUrl: string; supplierPaymentEnabled: boolean; supplierCreateTokenUrl: string; supplierCreateApiUrl: string; supplierUpdateApiUrl: string; supplierCreationEnabled: boolean; stockReceiptOptionsUrl: string; stockReceiptCreateUrl: string; stockReceiptEnabled: boolean; financeApiUrl: string; payrollApiUrl: string; mySalaryApiUrl: string; employeesApiUrl: string; settingsApiUrl: string; csrfToken: string
  reactOverviewUrl: string; reactOrdersUrl: string; reactClientsUrl: string; reactServicesUrl: string; reactStockUrl: string; reactSuppliersUrl: string; reactFinanceUrl: string; reactPayrollUrl: string; reactDistributionsUrl: string; mySalaryUrl: string; reactEmployeesUrl: string; reactSettingsUrl: string; orderCreateUrl: string; reactOrderCreateUrl: string; intakeApiUrl: string
  analyticsApiUrl: string; reactAnalyticsUrl: string
  organizationsUrl: string; legacyUrl: string; siteUrl: string
}
const entries: {key: Section; title: string; Icon: typeof ClipboardList; group: string}[] = [
  {key: 'orders', title: 'Ремонты', Icon: ClipboardList, group: 'Рабочее место'},
  {key: 'clients', title: 'Клиенты', Icon: Users, group: 'Рабочее место'},
  {key: 'services', title: 'Услуги', Icon: Wrench, group: 'Рабочее место'},
  {key: 'stock', title: 'Склад', Icon: Boxes, group: 'Учёт'},
  {key: 'suppliers', title: 'Поставщики', Icon: Truck, group: 'Учёт'},
  {key: 'analytics', title: 'Аналитика', Icon: ChartNoAxesCombined, group: 'Учёт'},
  {key: 'finance', title: 'Финансы', Icon: Wallet, group: 'Учёт'},
  {key: 'payroll', title: 'Зарплаты', Icon: CreditCard, group: 'Учёт'},
  {key: 'staff', title: 'Сотрудники', Icon: BriefcaseBusiness, group: 'Управление'},
  {key: 'settings', title: 'Настройки', Icon: Settings, group: 'Управление'},
]

export default function App({newRepair, newWorksUrl, newAvailableUrl, newFinishUrl, newAdvanceUrl, page, apiUrl, dashboardUrl, ordersApiUrl, orderDetailApiUrl, clientsApiUrl, clientDetailApiUrl, clientCreateTokenUrl, servicesApiUrl, serviceCreateTokenUrl, stockApiUrl, stockSuppliersApiUrl, stockHistoryApiUrl, stockReturnAvailableUrl, stockReturnEnabled, supplierDetailApiUrl, supplierHistoryApiUrl, supplierPaymentOptionsUrl, supplierPaymentCreateUrl, supplierPaymentEnabled, stockReceiptOptionsUrl, stockReceiptCreateUrl, stockReceiptEnabled, analyticsApiUrl, reactAnalyticsUrl, financeApiUrl, payrollApiUrl, mySalaryApiUrl, employeesApiUrl, settingsApiUrl, csrfToken, reactOrdersUrl, reactClientsUrl, reactServicesUrl, reactStockUrl, reactSuppliersUrl, reactFinanceUrl, reactPayrollUrl, reactDistributionsUrl, mySalaryUrl, reactEmployeesUrl, reactSettingsUrl, orderCreateUrl, reactOrderCreateUrl, intakeApiUrl, legacyUrl, siteUrl, supplierCreateTokenUrl, supplierCreateApiUrl, supplierUpdateApiUrl, supplierCreationEnabled}: Props) {
  const [showIntake, setShowIntake] = useState(page === 'order_new')
  const [ordersSearch] = useState(page === 'orders' ? window.location.search : '')
  const intakeOpenedHere = useRef(false)
  const intakeOpener = useRef<HTMLAnchorElement | null>(null)
  const intakeDirty = useRef(false)
  const [context, setContext] = useState<RepairContext | null>(null)
  const [error, setError] = useState('')
  const [retry, setRetry] = useState(0)
  const [open, setOpen] = useState(false)
  const [logoFailed, setLogoFailed] = useState(false)
  const [planningBadges, setPlanningBadges] = useState<{appointments:number;capacity_percent:number}|null>(null)
  const hasPlanning = Boolean(context?.planning_links?.length)
  useEffect(() => {
    if (!hasPlanning) {setPlanningBadges(null);return}
    const controller = new AbortController();let pending=false
    const refresh = async () => {
      if (document.hidden || pending) return
      pending=true
      try {
        const response=await fetch(apiUrl.replace(/context\/$/, 'planning/badges/'), {credentials:'same-origin',signal:controller.signal})
        if(response.ok){const data=await response.json();if(!controller.signal.aborted)setPlanningBadges(data)}
        else if(!controller.signal.aborted)setPlanningBadges(null)
      } catch { /* Navigation indicators never block the CRM. */ } finally {pending=false}
    }
    void refresh();const timer=window.setInterval(refresh,30000)
    window.addEventListener('focus',refresh);document.addEventListener('visibilitychange',refresh);window.addEventListener('planning-updated',refresh)
    return () => {controller.abort();clearInterval(timer);window.removeEventListener('focus',refresh);document.removeEventListener('visibilitychange',refresh);window.removeEventListener('planning-updated',refresh)}
  },[apiUrl,hasPlanning])

  function updateLogo(url: string | null) {
    setContext(current => current && {...current, organization: {...current.organization, logo_url: url}})
    setLogoFailed(false)
  }

  useEffect(() => {
    const controller = new AbortController()
    loadContext(apiUrl, controller.signal).then(data => {
      setContext(data)
      setError('')
    }).catch(reason => {
      if (controller.signal.aborted) return
      setError(reason instanceof Error ? reason.message : 'Не удалось загрузить рабочее пространство.')
    })
    return () => controller.abort()
  }, [apiUrl, retry])

  useEffect(() => {
    if (!open) return
    const onEscape = (event: KeyboardEvent) => {if (event.key === 'Escape') setOpen(false)}
    window.addEventListener('keydown', onEscape)
    return () => window.removeEventListener('keydown', onEscape)
  }, [open])

  useEffect(() => {
    const intakePath = new URL(reactOrderCreateUrl, window.location.origin).pathname
    const onHistory = () => {
      const isIntake = window.location.pathname === intakePath
      if (!isIntake && intakeDirty.current && !window.confirm('Закрыть форму? Введённые данные будут потеряны.')) {
        window.history.forward()
        return
      }
      if (!isIntake) intakeDirty.current = false
      intakeOpenedHere.current = isIntake && window.history.state?.repairIntakeModal === true
      setShowIntake(isIntake)
      if (!isIntake) window.requestAnimationFrame(() => intakeOpener.current?.focus())
    }
    window.addEventListener('popstate', onHistory)
    return () => window.removeEventListener('popstate', onHistory)
  }, [reactOrderCreateUrl])

  const openIntake = (event: MouseEvent<HTMLAnchorElement>) => {
    if (event.button !== 0 || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return
    event.preventDefault()
    intakeOpener.current = event.currentTarget
    intakeOpenedHere.current = true
    intakeDirty.current = false
    window.history.pushState({repairIntakeModal: true}, '', reactOrderCreateUrl)
    setShowIntake(true)
  }

  const closeIntake = () => {
    if (intakeOpenedHere.current) window.history.back()
    else window.location.assign(reactOrdersUrl)
  }

  return <div className="repair-app">
    {open && <button className="repair-scrim" type="button" aria-label="Закрыть меню" onClick={() => setOpen(false)}/>}
    <aside id="repair-navigation" className={`repair-sidebar${open ? ' is-open' : ''}`}>
      <div className="repair-brand">
        <span className={`repair-brand-mark${context?.organization.logo_url && !logoFailed ? ' has-logo' : ''}`}>
          {context?.organization.logo_url && !logoFailed
            ? <img src={context.organization.logo_url} alt="" onError={() => setLogoFailed(true)}/>
            : 'T'}
        </span>
        <span className="repair-brand-name">{context?.organization.name || 'Tehsfera'}<small>РЕМОНТ ТЕХНИКИ</small></span><button className="repair-close" type="button" aria-label="Закрыть меню" onClick={() => setOpen(false)}><X size={19}/></button></div>
      <div className="repair-workspace"><span className="repair-workspace-icon"><Wrench size={17}/></span><span><small>РАБОЧАЯ ОБЛАСТЬ</small><strong>{context?.organization.name || 'Мастерская'}</strong></span></div>
      <nav aria-label="Разделы CRM">
        {context && entries.filter(entry => context.sections[entry.key]).map((entry, index, all) => {
          const previous = all[index - 1]
          return <div key={entry.key}>
            {(!previous || previous.group !== entry.group) && <p className="repair-nav-group">{entry.group}</p>}
            {entry.key === 'orders'
                ? <a className={`repair-nav-item${page === 'orders' || page === 'order_detail' || page === 'order_new' ? ' is-active' : ''}`} href={reactOrdersUrl} aria-current={page === 'orders' || page === 'order_detail' || page === 'order_new' ? 'page' : undefined}><entry.Icon size={17}/><span>{entry.title}</span></a>
              : entry.key === 'clients'
                ? <a className={`repair-nav-item${page === 'clients' || page === 'client_detail' ? ' is-active' : ''}`} href={reactClientsUrl} aria-current={page === 'clients' || page === 'client_detail' ? 'page' : undefined}><entry.Icon size={17}/><span>{entry.title}</span></a>
              : entry.key === 'services'
                ? <a className={`repair-nav-item${page === 'services' ? ' is-active' : ''}`} href={reactServicesUrl} aria-current={page === 'services' ? 'page' : undefined}><entry.Icon size={17}/><span>{entry.title}</span></a>
              : entry.key === 'stock'
                ? <a className={`repair-nav-item${page === 'stock' ? ' is-active' : ''}`} href={reactStockUrl} aria-current={page === 'stock' ? 'page' : undefined}><entry.Icon size={17}/><span>{entry.title}</span></a>
              : entry.key === 'suppliers'
                ? <a className={`repair-nav-item${page === 'suppliers' || page === 'supplier_detail' ? ' is-active' : ''}`} href={reactSuppliersUrl} aria-current={page === 'suppliers' || page === 'supplier_detail' ? 'page' : undefined}><entry.Icon size={17}/><span>{entry.title}</span></a>
              : entry.key === 'analytics'
                ? <a className={`repair-nav-item${page === 'analytics' ? ' is-active' : ''}`} href={reactAnalyticsUrl} aria-current={page === 'analytics' ? 'page' : undefined}><entry.Icon size={17}/><span>{entry.title}</span></a>
              : entry.key === 'finance'
                ? <a className={`repair-nav-item${page === 'finance' ? ' is-active' : ''}`} href={reactFinanceUrl} aria-current={page === 'finance' ? 'page' : undefined}><entry.Icon size={17}/><span>{entry.title}</span></a>
              : entry.key === 'payroll'
                ? <a className={`repair-nav-item${page === 'payroll' || page === 'distributed' || page === 'my_salary' ? ' is-active' : ''}`} href={context?.role.code === 'master' ? mySalaryUrl : context.payroll_mode === 'distributed' ? reactDistributionsUrl : reactPayrollUrl} aria-current={page === 'payroll' || page === 'distributed' || page === 'my_salary' ? 'page' : undefined}><entry.Icon size={17}/><span>{context?.role.code === 'master' ? 'Моя зарплата' : context.payroll_mode === 'distributed' ? 'Распределяемые расходы' : entry.title}</span></a>
              : entry.key === 'staff'
                ? <a className={`repair-nav-item${page === 'employees' ? ' is-active' : ''}`} href={reactEmployeesUrl} aria-current={page === 'employees' ? 'page' : undefined}><entry.Icon size={17}/><span>{entry.title}</span></a>
              : entry.key === 'settings'
                ? <a className={`repair-nav-item${page === 'settings' ? ' is-active' : ''}`} href={reactSettingsUrl} aria-current={page === 'settings' ? 'page' : undefined}><entry.Icon size={17}/><span>{entry.title}</span></a>
              : <span className="repair-nav-item is-unavailable" aria-disabled="true"><entry.Icon size={17}/><span>{entry.title}</span><small>Скоро</small></span>}
            {entry.key === 'orders' && context.planning_links?.map(link => <a key={link.kind} className={`repair-nav-item${page === link.kind ? ' is-active' : ''}`} href={link.url}>{link.kind === 'appointments' ? <CalendarDays size={17}/> : <Gauge size={17}/>}<span>{link.title}</span>{planningBadges && <span className={`repair-nav-indicator${link.kind === 'capacity' && planningBadges.capacity_percent > 100 ? ' is-overloaded' : ''}`} title={link.kind === 'appointments' ? 'Ожидающие записи на сегодня и будущие дни' : 'Загрузка мастерской на сегодня'} aria-label={link.kind === 'appointments' ? `Ожидающих записей: ${planningBadges.appointments}` : `Загрузка на сегодня: ${planningBadges.capacity_percent}%`}>{link.kind === 'appointments' ? planningBadges.appointments : `${planningBadges.capacity_percent}%`}</span>}</a>)}
          </div>
        })}
      </nav>

    </aside>
    <div className="repair-stage">
      <header className="repair-topbar">
        <button className="repair-menu-button" type="button" aria-label="Открыть меню" aria-controls="repair-navigation" aria-expanded={open} onClick={() => setOpen(true)}><Menu size={21}/></button>
        <div className="repair-top-title"><strong>{page === 'orders' || page === 'order_detail' || page === 'order_new' ? 'Ремонты' : page === 'appointments' ? 'Записи на ремонт' : page === 'capacity' ? 'Загрузка мастерской' : page === 'clients' || page === 'client_detail' ? 'Клиенты' : page === 'services' ? 'Услуги' : page === 'stock' ? 'Склад' : page === 'suppliers' || page === 'supplier_detail' ? 'Поставщики' : page === 'analytics' ? 'Аналитика' : page === 'finance' ? 'Финансы' : page === 'payroll' ? 'Зарплаты' : page === 'my_salary' ? 'Моя зарплата' : page === 'employees' ? 'Сотрудники' : page === 'settings' ? 'Настройки' : page === 'distributed' ? 'Распределяемые расходы' : 'Ремонты'}</strong><span>Рабочее пространство</span></div>
        <div className="repair-top-actions">
          <span className="repair-top-org">{context?.organization.name || 'Ремонт техники'}</span>
          <span className="repair-role">{context?.role.label || '—'}</span>
          <a className="repair-site-return" href={siteUrl}><House size={15} aria-hidden="true"/><span>На сайт</span></a>

        </div>
      </header>
      <main className={`repair-content${page === 'orders' || page === 'order_new' || page === 'appointments' || page === 'capacity' ? ' repair-content--orders' : ''}`}>
        {!context && !error && <section className="repair-panel" role="status"><p>Подключаем мастерскую…</p></section>}
        {error && <section className="repair-panel repair-error" role="alert"><h2>Не удалось открыть CRM</h2><p>{error}</p><button type="button" onClick={() => {setError(''); setRetry(value => value + 1)}}>Повторить</button></section>}
        {context && (page === 'appointments' || page === 'capacity') && <PlanningPage mode={page} baseUrl={reactOrdersUrl.replace(/orders\/$/, '')} intakeApiUrl={intakeApiUrl} csrfToken={csrfToken} reactOrdersUrl={reactOrdersUrl}/>}
        {context && (page === 'orders' || page === 'order_new') && <OrdersPage apiUrl={ordersApiUrl} dashboardUrl={dashboardUrl} reactOrdersUrl={reactOrdersUrl} orderCreateUrl={reactOrderCreateUrl} legacyUrl={legacyUrl} csrfToken={csrfToken} searchOverride={ordersSearch} onCreate={openIntake}/>}
        {context && page === 'clients' && <ClientsPage apiUrl={clientsApiUrl} reactClientsUrl={reactClientsUrl} tokenUrl={clientCreateTokenUrl} csrfToken={csrfToken} canWrite={context.role.code === 'owner' || context.role.code === 'admin'}/>}
        {context && page === 'client_detail' && <ClientDetailPage apiUrl={clientDetailApiUrl} reactClientsUrl={reactClientsUrl} csrfToken={csrfToken} canWrite={context.role.code === 'owner' || context.role.code === 'admin'}/>}
        {context && page === 'services' && <ServicesPage apiUrl={servicesApiUrl} reactUrl={reactServicesUrl} tokenUrl={serviceCreateTokenUrl} csrfToken={csrfToken}/>}
        {context && page === 'stock' && <StockPage apiUrl={stockApiUrl} suppliersApiUrl={stockSuppliersApiUrl} historyApiUrl={stockHistoryApiUrl} receiptOptionsUrl={stockReceiptOptionsUrl} receiptCreateUrl={stockReceiptCreateUrl} receiptEnabled={stockReceiptEnabled} returnAvailableUrl={stockReturnAvailableUrl} returnEnabled={stockReturnEnabled} csrfToken={csrfToken} reactUrl={reactStockUrl} reactSuppliersUrl={reactSuppliersUrl}/>}
        {context && page === 'payroll' && <PayrollPage apiUrl={payrollApiUrl} csrfToken={csrfToken} distributionsUrl={context.can_view_distributions ? reactDistributionsUrl : ''}/>}
        {context && page === 'my_salary' && <MySalaryPage apiUrl={mySalaryApiUrl}/>}
        {context && page === 'employees' && <EmployeesPage apiUrl={employeesApiUrl} csrfToken={csrfToken} canManage={context.role.code === 'owner'}/>}
        {context && page === 'settings' && <SettingsPage onLogoSaved={updateLogo} apiUrl={settingsApiUrl} csrfToken={csrfToken} canTransferClients={context.role.code === 'owner'}/>}
        {context && page === 'distributed' && <DistributedExpensePage apiUrl={payrollApiUrl.replace(/periods\/$/, 'distributions/')} csrfToken={csrfToken} payrollUrl={reactPayrollUrl} fullPayroll={context.payroll_mode === 'full'}/>}
        {context?.sections.analytics && page === 'analytics' && <AnalyticsPage apiUrl={analyticsApiUrl}/>}
        {context && page === 'finance' && (context.finance_mode === 'entries' ? <FinanceEntriesPage apiUrl={financeApiUrl} csrfToken={csrfToken}/> : <FinancePage apiUrl={financeApiUrl} reactUrl={reactFinanceUrl} csrfToken={csrfToken}/>)}
        {context && (page === 'suppliers' || page === 'supplier_detail') && <SuppliersPage page={page} listApiUrl={stockSuppliersApiUrl} detailApiUrl={supplierDetailApiUrl} historyApiUrl={supplierHistoryApiUrl} paymentOptionsUrl={supplierPaymentOptionsUrl} paymentCreateUrl={supplierPaymentCreateUrl} paymentEnabled={supplierPaymentEnabled} correctionEnabled={context.role.code === 'owner'} tokenUrl={supplierCreateTokenUrl} createApiUrl={supplierCreateApiUrl} updateApiUrl={supplierUpdateApiUrl} creationEnabled={supplierCreationEnabled} csrfToken={csrfToken} reactUrl={reactSuppliersUrl} stockUrl={reactStockUrl}/>}
        {context && page === 'order_detail' && (newRepair ? <ExperimentalRepairWorkspace worksUrl={newWorksUrl} detailUrl={orderDetailApiUrl} availableUrl={newAvailableUrl} finishUrl={newFinishUrl} advanceUrl={newAdvanceUrl} csrfToken={csrfToken}/> : <RepairOrderWorkspace apiUrl={orderDetailApiUrl} reactOrdersUrl={reactOrdersUrl} csrfToken={csrfToken}/>)}
        {context && showIntake && <OrderNewPage apiUrl={intakeApiUrl} reactOrdersUrl={reactOrdersUrl} legacyCreateUrl={orderCreateUrl} csrfToken={csrfToken} onClose={closeIntake} onDirtyChange={dirty => {intakeDirty.current = dirty}}/>}
      </main>
    </div>
  </div>
}
