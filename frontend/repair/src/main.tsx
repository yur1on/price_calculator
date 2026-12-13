import React from 'react'
import {createRoot} from 'react-dom/client'
import App from './App'
import ExperimentalRepairWorkspace from './ExperimentalRepairWorkspace'
import OrderNewPage from './OrderNewPage'
import './styles.css'

const root = document.getElementById('root')
if (root) {
  createRoot(root).render(<React.StrictMode>
    {root.dataset.page === 'experimental_intake' ? <OrderNewPage apiUrl={root.dataset.apiUrl || ''} createUrl={root.dataset.createUrl || ''} reactOrdersUrl="/" legacyCreateUrl="/" csrfToken={root.dataset.csrfToken || ''} onClose={() => window.history.back()} onDirtyChange={() => {}}/> : root.dataset.page === 'experimental_repair' ? <ExperimentalRepairWorkspace worksUrl={root.dataset.worksUrl || ''} detailUrl={root.dataset.detailUrl || ''} availableUrl={root.dataset.availableUrl || ''} finishUrl={root.dataset.finishUrl || ''} advanceUrl={root.dataset.advanceUrl || ''} csrfToken={root.dataset.csrfToken || ''}/> : <App
      page={root.dataset.page === 'appointments' ? 'appointments' : root.dataset.page === 'capacity' ? 'capacity' : root.dataset.page === 'order_detail' ? 'order_detail' : root.dataset.page === 'order_new' ? 'order_new' : root.dataset.page === 'client_detail' ? 'client_detail' : root.dataset.page === 'clients' ? 'clients' : root.dataset.page === 'services' ? 'services' : root.dataset.page === 'stock' ? 'stock' : root.dataset.page === 'analytics' ? 'analytics' : root.dataset.page === 'finance' ? 'finance' : root.dataset.page === 'payroll' ? 'payroll' : root.dataset.page === 'my_salary' ? 'my_salary' : root.dataset.page === 'employees' ? 'employees' : root.dataset.page === 'settings' ? 'settings' : root.dataset.page === 'distributed' ? 'distributed' : root.dataset.page === 'suppliers' ? 'suppliers' : root.dataset.page === 'supplier_detail' ? 'supplier_detail' : 'orders'}
      newRepair={root.dataset.newRepair === 'true'} newWorksUrl={root.dataset.newWorksUrl || ''} newAvailableUrl={root.dataset.newAvailableUrl || ''} newFinishUrl={root.dataset.newFinishUrl || ''} newAdvanceUrl={root.dataset.newAdvanceUrl || ''}
      analyticsApiUrl={root.dataset.analyticsApiUrl || ''} reactAnalyticsUrl={root.dataset.reactAnalyticsUrl || ''}
      apiUrl={root.dataset.apiUrl || ''} dashboardUrl={root.dataset.dashboardUrl || ''}
      ordersApiUrl={root.dataset.ordersApiUrl || ''} reactOverviewUrl={root.dataset.reactOverviewUrl || ''}
      orderDetailApiUrl={root.dataset.orderDetailApiUrl || ''}
      clientsApiUrl={root.dataset.clientsApiUrl || ''} clientDetailApiUrl={root.dataset.clientDetailApiUrl || ''}
      clientCreateTokenUrl={root.dataset.clientCreateTokenUrl || ''}
      servicesApiUrl={root.dataset.servicesApiUrl || ''} serviceCreateTokenUrl={root.dataset.serviceCreateTokenUrl || ''}
      stockApiUrl={root.dataset.stockApiUrl || ''} financeApiUrl={root.dataset.financeApiUrl || ''} payrollApiUrl={root.dataset.payrollApiUrl || ''} mySalaryApiUrl={root.dataset.mySalaryApiUrl || ''} employeesApiUrl={root.dataset.employeesApiUrl || ''} settingsApiUrl={root.dataset.settingsApiUrl || ''} stockSuppliersApiUrl={root.dataset.stockSuppliersApiUrl || ''} stockHistoryApiUrl={root.dataset.stockHistoryApiUrl || ''}
      stockReturnAvailableUrl={root.dataset.stockReturnAvailableUrl || ''} stockReturnEnabled={root.dataset.stockReturnEnabled === 'true'}
      supplierDetailApiUrl={root.dataset.supplierDetailApiUrl || ''} supplierHistoryApiUrl={root.dataset.supplierHistoryApiUrl || ''}
      supplierPaymentOptionsUrl={root.dataset.supplierPaymentOptionsUrl || ''} supplierPaymentCreateUrl={root.dataset.supplierPaymentCreateUrl || ''}
      supplierPaymentEnabled={root.dataset.supplierPaymentEnabled === 'true'}
      supplierCreateTokenUrl={root.dataset.supplierCreateTokenUrl || ''} supplierCreateApiUrl={root.dataset.supplierCreateApiUrl || ''} supplierUpdateApiUrl={root.dataset.supplierUpdateApiUrl || ''}
      supplierCreationEnabled={root.dataset.supplierCreationEnabled === 'true'}
      stockReceiptOptionsUrl={root.dataset.stockReceiptOptionsUrl || ''} stockReceiptCreateUrl={root.dataset.stockReceiptCreateUrl || ''}
      stockReceiptEnabled={root.dataset.stockReceiptEnabled === 'true'}
      csrfToken={root.dataset.csrfToken || ''}
      reactOrdersUrl={root.dataset.reactOrdersUrl || ''}
      reactClientsUrl={root.dataset.reactClientsUrl || ''}
      reactServicesUrl={root.dataset.reactServicesUrl || ''}
      reactStockUrl={root.dataset.reactStockUrl || ''} reactFinanceUrl={root.dataset.reactFinanceUrl || ''} reactPayrollUrl={root.dataset.reactPayrollUrl || ''} mySalaryUrl={root.dataset.mySalaryUrl || ''}
      reactDistributionsUrl={root.dataset.reactDistributionsUrl || ''} reactEmployeesUrl={root.dataset.reactEmployeesUrl || ''} reactSettingsUrl={root.dataset.reactSettingsUrl || ''}
      reactSuppliersUrl={root.dataset.reactSuppliersUrl || ''}
      orderCreateUrl={root.dataset.orderCreateUrl || ''} organizationsUrl={root.dataset.organizationsUrl || ''}
      reactOrderCreateUrl={root.dataset.reactOrderCreateUrl || ''}
      intakeApiUrl={root.dataset.intakeApiUrl || ''}
      legacyUrl={root.dataset.legacyUrl || ''}
      siteUrl={root.dataset.siteUrl || '/'}
    />}
  </React.StrictMode>)
}
