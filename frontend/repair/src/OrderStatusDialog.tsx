import {useEffect, useRef, useState} from 'react'
import {createPortal} from 'react-dom'
import {Box, Layers, Pencil, Plus, Trash2, Wrench} from 'lucide-react'
import {loadAvailableParts, loadOrderDetail, loadOrderParts, loadRepairTasks,
  postOrderWork, postPartAction, type AvailablePart, type OrderParts, type RepairOrderDetail, type WorkInput,
  type RepairTaskRow} from './api'
import {workTotal} from './workTotal'
import ManualPartCosts, {validManualPartCosts, type ManualPartDraft} from './ManualPartCosts'

type Choice = RepairOrderDetail['actions']['status']['allowed'][number]
type Props = {
  order: RepairOrderDetail; choice: Choice; pending: boolean; error: string
  csrfToken: string; apiUrl: string
  onWorkChanged: () => Promise<RepairOrderDetail>
  onClose: () => void; onSubmit: (fields: Record<string, string>) => void
  onPartialChange: () => void; onCompleted: () => void
}

type CompletionAttempt = {
  result: string; price: string; calculateFromWorks: boolean; logKey: string; logId: number | null; logSaved: boolean
  priceToken: string | null; priceSaved: boolean
  statusKey: string | null; statusRevision: number | null
}
type DraftWork = {key: string; name: string; quantity: string; unit_price: string; comment: string;
  token: string | null; savedId: number | null}
const newDraft = (): DraftWork => ({key: crypto.randomUUID(), name: '', quantity: '1', unit_price: '',
  comment: '', token: null, savedId: null})
const decimal = (value: string) => Number(value.replace(',', '.'))
const workSignature = (work: RepairOrderDetail['works'][number]) => JSON.stringify([
  work.id, work.name, work.quantity && decimal(work.quantity),
  work.unit_price && decimal(work.unit_price), work.comment || '',
])

async function postForm<T>(url: string, fields: Record<string, string>, csrfToken: string): Promise<T> {
  const response = await fetch(url, {
    method: 'POST', credentials: 'same-origin',
    headers: {'Content-Type': 'application/x-www-form-urlencoded', Accept: 'application/json', 'X-CSRFToken': csrfToken},
    body: new URLSearchParams(fields),
  })
  const data = await response.json().catch(() => null) as {error?: string; errors?: Record<string, string[]>} | null
  if (response.redirected || response.status === 401) throw new Error('Сессия завершилась. Войдите повторно.')
  if (!response.ok) throw new Error(data?.error || Object.values(data?.errors || {}).flat().join(' ') || (response.status === 403
    ? 'Действие запрещено или истекла защита формы.' : 'Не удалось сохранить действие.'))
  if (!data) throw new TypeError('Ответ сервера не получен. Повторите запрос с тем же ключом.')
  return data as T
}

export default function OrderStatusDialog({order, choice, pending, error, csrfToken, apiUrl, onWorkChanged, onClose, onSubmit, onPartialChange, onCompleted}: Props) {
  const [reason, setReason] = useState('')
  const [confirmed, setConfirmed] = useState(false)
  const [busy, setBusy] = useState(false)
  const [stepError, setStepError] = useState('')
  const [editing, setEditing] = useState<{id: number; url: string; fields: Omit<WorkInput, 'template_id'>} | null>(null)
  const [deleting, setDeleting] = useState<{id: number; name: string; url: string; token: string} | null>(null)
  const [workBusy, setWorkBusy] = useState(false)
  const workLock = useRef(false)
  const [savedWork, setSavedWork] = useState(order.actions.status.completion.has_work)
  const [freeConfirmed, setFreeConfirmed] = useState(false)
  const [uncertain, setUncertain] = useState(false)
  const [parts, setParts] = useState<OrderParts | null>(null)
  const [savedTasks, setSavedTasks] = useState<RepairTaskRow[]>([])
  const [partsError, setPartsError] = useState('')
  const [partsOpen, setPartsOpen] = useState(false)
  const [partQuery, setPartQuery] = useState('')
  const [available, setAvailable] = useState<AvailablePart[]>([])
  const [searching, setSearching] = useState(false)
  const [manualParts, setManualParts] = useState<ManualPartDraft[]>([])
  const [draftParts, setDraftParts] = useState<AvailablePart[]>([])
  const [draftWorks, setDraftWorks] = useState<DraftWork[]>([])
  const [editingDraft, setEditingDraft] = useState<string | null>(null)
  const [partQuantities, setPartQuantities] = useState<Record<number, number>>({})
  const attempt = useRef<CompletionAttempt | null>(null)
  const taskAttempts = useRef(new Map<string, {key: string; fields: Record<string, string>}>())
  const dialog = useRef<HTMLDivElement>(null)
  const closeRef = useRef(onClose)
  const pendingRef = useRef(pending)
  pendingRef.current = pending || busy || workBusy
  const isReady = choice.value === 'ready'
  const unfinished = order.actions.status.completion.unfinished_tasks
  const fixedPrice = order.pricing.final_price ?? order.actions.final_price.advance_agreed ?? null
  const savedTotal = order.pricing.works_total
  const pendingWorks = draftWorks.filter(draft => !order.works.some(work => draft.savedId === work.id))
  const price = fixedPrice ?? (savedTotal === null ? null : workTotal(savedTotal, pendingWorks))
  const hasWork = order.works.length > 0 || draftWorks.some(work => work.name.trim()) || savedWork
  const freeRepair = hasWork && order.pricing.final_price === null && price !== null && Number(price) === 0
  useEffect(() => {
    if (!isReady || order.work_policy_version !== 2 || !order.task_can_manage) return
    const controller = new AbortController()
    loadRepairTasks(order.task_api_url, controller.signal).then(data => setSavedTasks(data.items)).catch(cause => {
      if (!controller.signal.aborted) setStepError(cause instanceof Error ? cause.message : 'Не удалось загрузить задачи ремонта.')
    })
    return () => controller.abort()
  }, [isReady, order.task_api_url, order.task_can_manage, order.work_policy_version])
  useEffect(() => {
    if (!isReady || !order.parts_api_url) return
    const controller = new AbortController()
    loadOrderParts(order.parts_api_url, controller.signal).then(setParts).catch(cause => {
      if (!controller.signal.aborted) setPartsError(cause instanceof Error ? cause.message : 'Не удалось загрузить детали заказа.')
    })
    return () => controller.abort()
  }, [isReady, order.parts_api_url])
  useEffect(() => {
    if (!partsOpen || !order.parts_api_url) return
    const controller = new AbortController()
    const timer = window.setTimeout(() => {
      setSearching(true); setPartsError('')
      const url = new URL('available/', new URL(order.parts_api_url!, window.location.origin))
      url.searchParams.set('q', partQuery)
      loadAvailableParts(url.toString(), controller.signal).then(data => setAvailable(data.items)).catch(cause => {
        if (!controller.signal.aborted) setPartsError(cause instanceof Error ? cause.message : 'Не удалось найти запчасти.')
      }).finally(() => {if (!controller.signal.aborted) setSearching(false)})
    }, 200)
    return () => {window.clearTimeout(timer); controller.abort()}
  }, [partsOpen, partQuery, order.parts_api_url])
  const installedItems = parts?.items.filter(item => item.status === 'installed') || []
  const draftIds = new Set(draftParts.map(item => item.id))
  const availableGroups = [...new Map(available.map(item => [item.catalog_id, item])).values()].map(item => ({
    ...item,
    items: available.filter(row => row.catalog_id === item.catalog_id && !draftIds.has(row.id)),
  })).filter(group => group.items.length > 0)
  useEffect(() => {
    const root = document.getElementById('root')
    const inert = root?.inert || false
    const overflow = document.body.style.overflow
    if (root) root.inert = true
    document.body.style.overflow = 'hidden'
    dialog.current?.focus()
    const onKey = (event: KeyboardEvent) => {
      if (event.key === 'Escape' && !pendingRef.current) {event.preventDefault(); closeRef.current()}
    }
    document.addEventListener('keydown', onKey)
    return () => {
      document.removeEventListener('keydown', onKey)
      if (root) root.inert = inert
      document.body.style.overflow = overflow
    }
  }, [])
  const dirty = Boolean(reason || confirmed || draftParts.length || manualParts.length || draftWorks.length || editing || deleting)
  function close() {
    if (pending || busy || workBusy) return
    if (dirty && !window.confirm('Закрыть окно и потерять введённые данные?')) return
    onClose()
  }
  closeRef.current = close
  function beginEdit(work: RepairOrderDetail['works'][number]) {
    if (!work.id || !work.actions) return
    if (attempt.current) {setStepError('Сначала завершите или проверьте ранее отправленную операцию.'); return}
    setStepError(''); setDeleting(null)
    setEditing({id: work.id, url: work.actions.update.url, fields: {name: work.name, quantity: work.quantity || '1', unit_price: work.unit_price || '', comment: work.comment || '', token: work.actions.update.token}})
  }
  function beginDelete(work: RepairOrderDetail['works'][number]) {
    if (!work.id || !work.actions || work.actions.delete.blocked_reason) return
    if (attempt.current) {setStepError('Сначала завершите или проверьте ранее отправленную операцию.'); return}
    setStepError(''); setEditing(null)
    setDeleting({id: work.id, name: work.name, url: work.actions.delete.url, token: work.actions.delete.token})
  }
  async function mutateSavedWork(kind: 'edit' | 'delete') {
    if (workLock.current || (kind === 'edit' ? !editing : !deleting)) return
    workLock.current = true; setWorkBusy(true); setStepError('')
    try {
      if (kind === 'edit' && editing) await postOrderWork(editing.url, editing.fields, csrfToken)
      if (kind === 'delete' && deleting) await postOrderWork(deleting.url, {token: deleting.token}, csrfToken)
      const fresh = await onWorkChanged()
      setSavedWork(fresh.actions.status.completion.has_work)
      setEditing(null); setDeleting(null)
      if (fresh.work_policy_version === 2 && fresh.task_can_manage) {
        const tasks = await loadRepairTasks(fresh.task_api_url, new AbortController().signal)
        setSavedTasks(tasks.items)
      }
    } catch (cause) {
      setStepError(cause instanceof Error ? cause.message : 'Не удалось изменить работу.')
    } finally {workLock.current = false; setWorkBusy(false)}
  }
  function addDraft(group: (typeof availableGroups)[number]) {
    const count = Math.max(1, Math.min(group.items.length, partQuantities[group.catalog_id] || 1))
    setDraftParts(current => [...current, ...group.items.slice(0, count)])
    setPartQuantities(current => ({...current, [group.catalog_id]: 1}))
    setPartsOpen(false)
  }
  function updateDraft(key: string, field: 'name' | 'quantity' | 'unit_price' | 'comment', value: string) {
    setDraftWorks(current => current.map(row => row.key === key ? {
      ...row, [field]: value, token: row.savedId ? row.token : null,
    } : row))
    setStepError('')
  }
  async function taskAction(task: RepairTaskRow, action: string, extra: Record<string, string> = {}) {
    const signature = `${task.id}:${action}`
    let request = taskAttempts.current.get(signature)
    if (!request) {
      request = {key: crypto.randomUUID(), fields: {action, expected_revision: String(task.revision), ...extra}}
      taskAttempts.current.set(signature, request)
    }
    try {
      const response = await postForm<{item: RepairTaskRow & {result_log_id?: number}}>(task.action_url,
        {...request.fields, operation_key: request.key}, csrfToken)
      taskAttempts.current.delete(signature)
      return response.item
    } catch (cause) {
      if (!(cause instanceof TypeError)) taskAttempts.current.delete(signature)
      throw cause
    }
  }
  async function createPricedTask(workId: number, title: string) {
    const signature = `create:${workId}`
    let request = taskAttempts.current.get(signature)
    if (!request) {
      request = {key: crypto.randomUUID(), fields: {
        title, plan_description: '', executor_id: '', is_required: '1', price_item_id: String(workId),
      }}
      taskAttempts.current.set(signature, request)
    }
    try {
      await postForm(order.task_api_url, {...request.fields, operation_key: request.key}, csrfToken)
      taskAttempts.current.delete(signature)
    } catch (cause) {
      if (!(cause instanceof TypeError)) taskAttempts.current.delete(signature)
      throw cause
    }
  }
  async function complete() {
    if (busy || workBusy) return
    if (!validManualPartCosts(manualParts)) {setStepError('Заполните название и закупочную стоимость каждой покупки без склада.'); return}
    if (editing || deleting) {setStepError('Сохраните или закройте изменение работы перед завершением.'); return}
    const description = [...order.works.filter(work => !draftWorks.some(draft => draft.savedId === work.id)).map(work => work.name),
      ...draftWorks.map(work => work.name.trim())].filter(Boolean).join('; ').slice(0, 200)
      || order.actions.status.completion.saved_result || ''
    const amount = price
    if (!description && !savedWork) {setStepError('Укажите выполненную работу или результат диагностики.'); return}
    if (amount === null) {
      setStepError('Проверьте количество и цену каждой работы.')
      return
    }
    if (freeRepair && !freeConfirmed) {
      setStepError('Подтвердите, что ремонт действительно бесплатный.')
      return
    }
    if (draftWorks.some(row => !row.name.trim() || !/^\d+(?:[.,]\d{1,2})?$/.test(row.quantity)
      || decimal(row.quantity) <= 0 || !/^\d+(?:[.,]\d{1,2})?$/.test(row.unit_price))) {
      setStepError('Укажите название, количество и цену каждой работы, включая 0 для бесплатной работы.')
      return
    }
    if (draftWorks.some(row => row.savedId === null) && !order.actions.work_add.can_add) {
      setStepError(order.actions.work_add.blocked_reason || 'Новые ценовые позиции для этого ремонта недоступны.')
      return
    }
    const existingLog = order.work_log.find(item => item.mine && item.description === description)
    const needsLog = Number(amount) === 0 || (order.work_policy_version === 1 && order.works.length + draftWorks.length === 1 && !existingLog)
    if (needsLog && !order.actions.work_log.can_add && !attempt.current?.logSaved && !existingLog) {
      setStepError('Запись выполненной работы недоступна для этого заказа или сотрудника.')
      return
    }
    const current = attempt.current || {
      result: description, price: amount, calculateFromWorks: fixedPrice === null, logKey: crypto.randomUUID(),
      logId: existingLog?.id || null, logSaved: Boolean(existingLog) || !needsLog,
      priceToken: null, priceSaved: order.pricing.final_price !== null,
      statusKey: null, statusRevision: null,
    }
    if (attempt.current && !uncertain) {
      if (!current.logSaved) current.result = description
      current.price = amount
    }
    attempt.current = current
    if (current.logSaved) setSavedWork(true)
    setBusy(true); setStepError('')
    let stage: 'works' | 'tasks' | 'parts' | 'log' | 'status' = 'works'
    try {
      const createdDraftById = new Map(draftWorks.filter(row => row.savedId !== null)
        .map(row => [row.savedId!, row]))
      let refreshed = await loadOrderDetail(apiUrl, new AbortController().signal)
      const baseline = new Map(order.works.filter(work => work.id).map(work => [work.id!, workSignature(work)]))
      const verifyWorks = (actual: RepairOrderDetail) => {
        if (!actual.work_details_visible) {
          if (JSON.stringify(actual.works.map(work => work.name)) !== JSON.stringify(order.works.map(work => work.name))) {
            throw new Error('Состав работ изменился. Обновите карточку.')
          }
          return
        }
        const known = new Set([...baseline.keys(), ...createdDraftById.keys()])
        if (actual.works.filter(work => work.id).length !== known.size) {
          throw new Error('Состав ценовых позиций изменился. Обновите карточку перед завершением.')
        }
        for (const work of actual.works) {
          if (!work.id || !known.has(work.id)) throw new Error('Состав работ изменился. Обновите карточку.')
          const original = baseline.get(work.id)
          if (original && original !== workSignature(work)) {
            throw new Error('Ценовая позиция изменена другим сотрудником. Обновите карточку.')
          }
          const draft = createdDraftById.get(work.id)
          if (draft && (work.name !== draft.name.trim()
            || decimal(work.quantity || '') !== decimal(draft.quantity)
            || decimal(work.unit_price || '') !== decimal(draft.unit_price))) {
            throw new Error('Сохранённая работа отличается от введённой. Обновите карточку.')
          }
        }
      }
      if (!uncertain || !draftWorks.some(row => row.token && row.savedId === null)) verifyWorks(refreshed)
      if (!current.statusKey) {
        if (refreshed.status !== order.status || refreshed.workflow_revision !== order.workflow_revision) {
          throw new Error('Состояние заказа изменилось. Обновите карточку перед завершением.')
        }
      }
      for (const draft of draftWorks) {
        if (draft.savedId !== null) continue
        const token = draft.token || refreshed.actions.work_add.token
        if (!token || !refreshed.actions.work_add.can_add) {
          throw new Error(refreshed.actions.work_add.blocked_reason || 'Добавление ценовой позиции стало недоступно. Обновите карточку.')
        }
        setDraftWorks(rows => rows.map(row => row.key === draft.key ? {...row, token} : row))
        const saved = await postForm<{id: number}>(refreshed.actions.work_add.url, {
          template_id: '', name: draft.name.trim(), quantity: draft.quantity.replace(',', '.'),
          unit_price: draft.unit_price.replace(',', '.'), comment: draft.comment.trim(), token,
        }, csrfToken)
        if (!saved.id) throw new TypeError('Ответ сервера не получен. Повторите отправку с тем же ключом работы.')
        setDraftWorks(rows => rows.map(row => row.key === draft.key ? {...row, savedId: saved.id, token} : row))
        createdDraftById.set(saved.id, draft)
        onPartialChange()
        refreshed = await loadOrderDetail(apiUrl, new AbortController().signal)
        verifyWorks(refreshed)
      }
      stage = 'tasks'
      if (refreshed.work_policy_version === 2 && refreshed.task_can_manage && refreshed.works.length) {
        let tasks = await loadRepairTasks(refreshed.task_api_url, new AbortController().signal)
        for (const work of refreshed.works) {
          if (!work.id || tasks.items.some(task => task.price_item_id === work.id)) continue
          await createPricedTask(work.id, work.name)
          tasks = await loadRepairTasks(refreshed.task_api_url, new AbortController().signal)
          onPartialChange()
        }
        for (const work of refreshed.works) {
          if (!work.id) continue
          let task = tasks.items.find(item => item.price_item_id === work.id)
          if (!task || task.state === 'done') continue
          if (task.state === 'canceled') throw new Error(`Задача «${work.name}» отменена. Проверьте состав работ.`)
          const taskResult = work.name
          if (task.state === 'planned') {
            await taskAction(task, 'start')
            tasks = await loadRepairTasks(refreshed.task_api_url, new AbortController().signal)
            task = tasks.items.find(item => item.price_item_id === work.id)!
          }
          if (!task.results.length) {
            const saved = await taskAction(task, 'result', {description: taskResult})
            if (saved.result_log_id && !current.logId) {
              current.logId = saved.result_log_id; current.logSaved = true; setSavedWork(true)
            }
            tasks = await loadRepairTasks(refreshed.task_api_url, new AbortController().signal)
            task = tasks.items.find(item => item.price_item_id === work.id)!
          }
          await taskAction(task, 'complete', {result_kind: 'work_done'})
          tasks = await loadRepairTasks(refreshed.task_api_url, new AbortController().signal)
          onPartialChange()
        }
      }
      stage = 'parts'
      if (order.parts_api_url) {
        let actual = await loadOrderParts(order.parts_api_url, new AbortController().signal)
        setParts(actual)
        if (draftParts.length && !actual.can_manage) {
          throw new Error(actual.blocked_reason || 'Установка запчастей недоступна.')
        }
        const installUrl = new URL('install/', new URL(order.parts_api_url, window.location.origin)).toString()
        for (const item of draftParts) {
          if (actual.items.some(row => row.item_id === item.id && row.status === 'installed')) continue
          try {
            await postPartAction(installUrl, csrfToken, item.id)
          } catch (failure) {
            try {actual = await loadOrderParts(order.parts_api_url, new AbortController().signal)}
            catch {throw new TypeError('Ответ склада не получен. Повторите завершение: уже установленные детали не спишутся повторно.')}
            setParts(actual)
            if (!actual.items.some(row => row.item_id === item.id && row.status === 'installed')) throw failure
          }
          try {actual = await loadOrderParts(order.parts_api_url, new AbortController().signal)}
          catch {throw new TypeError('Не удалось проверить установленную деталь. Повторите завершение с тем же выбором.')}
          setParts(actual)
          if (!actual.items.some(row => row.item_id === item.id && row.status === 'installed')) {
            throw new Error('Склад не подтвердил установку детали. Обновите карточку.')
          }
          onPartialChange()
        }
      } else if (draftParts.length) {
        throw new Error('Установка запчастей недоступна для этого сотрудника.')
      }
      stage = 'log'
      if (decimal(current.price) === 0 && !current.logId) {
        const ownLog = refreshed.work_log.find(item => item.mine && item.description === current.result)
        if (ownLog) {current.logId = ownLog.id; current.logSaved = true}
      }
      if (!current.logSaved || (decimal(current.price) === 0 && !current.logId)) {
        refreshed = await loadOrderDetail(apiUrl, new AbortController().signal)
        const priced = refreshed.works.filter(work => work.id)
        const chosenId = priced.length === 1 ? String(priced[0].id) : ''
        const response = await postForm<{item: {id: number}}>(order.actions.work_log.url!, {
          description: current.result, operation_key: current.logKey,
          ...(chosenId ? {price_item_id: chosenId} : {}),
        }, csrfToken)
        if (!response.item?.id) throw new TypeError('Ответ сервера не получен. Повторите запрос с тем же ключом.')
        current.logId = response.item.id
        current.logSaved = true
        setSavedWork(true)
        onPartialChange()
      }
      stage = 'status'
      refreshed = await loadOrderDetail(apiUrl, new AbortController().signal)
      if (refreshed.pricing.final_price !== null) {
        if (!current.priceSaved && Number(refreshed.pricing.final_price) !== Number(current.price)) {
          throw new Error('Итоговая стоимость была подтверждена другим сотрудником. Обновите карточку.')
        }
      } else {
        if (!refreshed.actions.final_price.can_confirm) {
          throw new Error('Подтверждение итоговой стоимости сейчас недоступно. Проверьте права, платежи и состояние заказа.')
        }
        current.priceToken ||= refreshed.actions.final_price.token
        if (!current.priceToken) throw new Error('Обновите форму итоговой стоимости.')
      }
      if (current.statusRevision === null) {
        refreshed = await loadOrderDetail(apiUrl, new AbortController().signal)
        const target = refreshed.actions.status.allowed.find(item => item.value === 'ready'
          && item.workflow_status_id === choice.workflow_status_id)
        if (!target) throw new Error('Переход в готовность изменился. Обновите карточку.')
        current.statusRevision = refreshed.workflow_revision
        current.statusKey = crypto.randomUUID()
      }
      if (!refreshed.actions.final_price.completion_url) throw new Error('Завершение ремонта недоступно. Обновите карточку.')
      await postForm(refreshed.actions.final_price.completion_url, {
        expected_agreed: refreshed.actions.final_price.expected_agreed || refreshed.pricing.agreed_price || '0',
        ...(current.calculateFromWorks ? {expected_works_total: current.price} : {final_price: current.price}),
        price_operation_key: current.priceToken || '',
        status_operation_key: current.statusKey!, workflow_revision: String(current.statusRevision),
        ...(choice.workflow_status_id ? {workflow_status_id: choice.workflow_status_id} : {}),
        ...(manualParts.length ? {manual_parts: JSON.stringify(manualParts.map(({name, cost}) => ({name, cost})))} : {}),
        completion_result: current.result,
        completion_reason: reason.trim(),
        free_confirmed: freeConfirmed ? '1' : '0', work_log_id: String(current.logId || ''),
      }, csrfToken)
      current.priceSaved = true
      attempt.current = null
      onCompleted()
    } catch (failure) {
      if (stage === 'log' && !(failure instanceof TypeError)) attempt.current = null
      if (stage === 'status' && failure instanceof Error && failure.message.includes('изменился')) {
        current.statusKey = null
        current.statusRevision = null
      }
      if (failure instanceof TypeError || (stage === 'status' && failure instanceof Error && failure.message.includes('Нет соединения'))) setUncertain(true)
      else setUncertain(false)
      setStepError(failure instanceof Error ? failure.message : 'Не удалось завершить ремонт. Повторите действие.')
      onPartialChange()
    } finally {
      setBusy(false)
    }
  }
  function submit() {
    if (isReady) void complete()
    else onSubmit({cancel_reason: reason.trim()})
  }
  return createPortal(<div className="repair-intake-overlay" onMouseDown={event => {if (event.target === event.currentTarget) close()}}>
    <div className={`repair-finance-dialog repair-status-dialog${isReady ? ' repair-legacy-completion' : ''}`} ref={dialog} tabIndex={-1} role="dialog" aria-modal="true" aria-label={isReady ? 'Завершить ремонт' : 'Отменить ремонт'}>
      <div className="repair-intake-modal-header"><div><h2>{isReady ? 'Завершить ремонт' : 'Отказ или отмена'}</h2>{isReady && <p className="repair-legacy-order-number">Заказ № {order.number}</p>}</div><button type="button" className="repair-intake-close" aria-label="Закрыть" onClick={close} disabled={pending || busy || workBusy}>×</button></div>
      <div className="repair-finance-form">
        {!isReady && <p>Заказ № {order.number} · {order.device.name || 'Устройство'}</p>}
        {isReady ? <>
          <div className="repair-completion-works">
            <div className="repair-legacy-heading"><span className="repair-completion-icon"><Wrench size={19}/></span><h3>Работы</h3></div>
            {(order.works.length > 0 || draftWorks.some(work => work.name)) && <div className="repair-completion-columns"><span>Название</span><span>Кол-во</span><span>Цена</span><span className="repair-completion-actions-label">Действия</span></div>}
            {order.works.filter(work => !work.id || !draftWorks.some(draft => draft.savedId === work.id)).map((work, index) => {
              const task = savedTasks.find(item => item.price_item_id === work.id && work.id != null)
              const linkedLogs = order.work_log.filter(item => (work.id != null && item.price_item_id === work.id) || (task && item.task_id === task.id))
              return <div className="repair-completion-work-row" key={work.id || `restricted-${index}`}>
              <strong>{work.name}</strong>{order.work_details_visible ? <><span className="repair-legacy-qty">{work.quantity}</span><span className="repair-legacy-price">{work.unit_price} {order.pricing.currency}{decimal(work.quantity || '0') !== 1 && <small>Сумма {work.total}</small>}</span></> : <span>Цена недоступна</span>}
              {work.comment && <small>{work.comment}</small>}
              {linkedLogs.map(log => <small key={log.id}>Результат: {log.description} · {log.author}</small>)}
              {task?.results.filter(log => !linkedLogs.some(item => item.id === log.id)).map(log => <small key={log.id}>Результат: {log.description} · {log.author}</small>)}
              {work.actions ? <div className="repair-work-action-row repair-work-inline-actions">
                <button type="button" disabled={pending || busy || workBusy || uncertain} onClick={() => beginEdit(work)} aria-label={`Изменить работу ${work.name}`} title="Изменить"><Pencil size={17}/></button>
                <button type="button" disabled={pending || busy || workBusy || uncertain || Boolean(work.actions.delete.blocked_reason)} onClick={() => beginDelete(work)} aria-label={`Удалить работу ${work.name}`} title="Удалить"><Trash2 size={17}/></button>
              </div> : <div className="repair-work-action-row repair-work-inline-actions">
                <button type="button" disabled aria-label={`Изменить работу ${work.name}`} title="Изменить"><Pencil size={17}/></button>
                <button type="button" disabled aria-label={`Удалить работу ${work.name}`} title="Удалить"><Trash2 size={17}/></button>
              </div>}
              {work.actions?.delete.blocked_reason && <small>{work.actions.delete.blocked_reason}</small>}
              {!work.actions && <small>{order.actions.work_add.blocked_reason || 'Изменение недоступно по вашим правам.'}</small>}
              {(editing?.id === work.id || deleting?.id === work.id) && stepError && <p className="repair-action-feedback is-error" role="alert">{stepError}</p>}
              {editing && editing.id === work.id && <form className="repair-completion-edit repair-completion-editor" onSubmit={event => {event.preventDefault(); void mutateSavedWork('edit')}}>
                <div className="repair-completion-editor-fields"><label>Название<input required maxLength={180} value={editing.fields.name} disabled={workBusy} onChange={event => setEditing(current => current && ({...current, fields: {...current.fields, name: event.target.value}}))}/></label>
                  <label>Количество<input required type="number" min="0.01" step="0.01" value={editing.fields.quantity} disabled={workBusy} onChange={event => setEditing(current => current && ({...current, fields: {...current.fields, quantity: event.target.value}}))}/></label>
                  <label>Цена, {order.pricing.currency}<input required type="number" min="0" step="0.01" value={editing.fields.unit_price} disabled={workBusy} onChange={event => setEditing(current => current && ({...current, fields: {...current.fields, unit_price: event.target.value}}))}/></label></div>
                <details open={Boolean(editing.fields.comment)}><summary>Комментарий к позиции</summary><input maxLength={255} value={editing.fields.comment} disabled={workBusy} onChange={event => setEditing(current => current && ({...current, fields: {...current.fields, comment: event.target.value}}))}/></details>
                <div className="repair-completion-editor-actions"><button type="submit" className="repair-completion-primary" disabled={workBusy}>Сохранить</button><button type="button" disabled={workBusy} onClick={() => setEditing(null)}>Отмена</button></div>
              </form>}
              {deleting && deleting.id === work.id && <div className="repair-work-confirm" role="group" aria-label={`Подтверждение удаления ${work.name}`}><p>Удалить работу «{work.name}»? Складские детали не возвращаются.</p><div><button type="button" disabled={workBusy} onClick={() => setDeleting(null)}>Отмена</button><button type="button" disabled={workBusy} onClick={() => void mutateSavedWork('delete')}>Подтвердить удаление</button></div></div>}
            </div>})}
            {savedTasks.filter(task => !task.price_item_id && task.state === 'done').map(task => <div className="repair-completion-work-row" key={`task-${task.id}`}><strong>{task.title}</strong>{task.results.map(log => <small key={log.id}>Результат: {log.description} · {log.author}</small>)}</div>)}
            {order.work_log.filter(log => !log.price_item_id && !log.task_id).map(log => <div className="repair-completion-work-row" key={`log-${log.id}`}><strong>Результат работы</strong><span>{log.description}</span><small>{log.author}</small></div>)}
            {draftWorks.map(work => <div className={`repair-completion-work-row repair-legacy-draft${editingDraft === work.key ? ' is-editing' : ''}`} key={work.key}>
              {editingDraft !== work.key && <><strong>{work.name || 'Новая работа'}</strong><span className="repair-legacy-qty">{work.quantity}</span><span className="repair-legacy-price">{work.unit_price || '—'} {order.pricing.currency}</span><div className="repair-work-action-row repair-work-inline-actions"><button type="button" aria-label={`Изменить ${work.name || 'работу'}`} title="Изменить" disabled={pending || busy || uncertain || work.savedId !== null} onClick={() => setEditingDraft(work.key)}><Pencil size={17}/></button><button type="button" aria-label={`Удалить ${work.name || 'работу'}`} title="Удалить" disabled={pending || busy || uncertain || work.savedId !== null} onClick={() => setDraftWorks(rows => rows.filter(row => row.key !== work.key))}><Trash2 size={17}/></button></div>{work.comment && <small>{work.comment}</small>}{work.savedId && <small role="status">Ценовая позиция сохранена.</small>}</>}
              {editingDraft === work.key && <div className="repair-completion-editor repair-legacy-editor">
                <div className="repair-completion-editor-fields"><label>Название<input maxLength={180} value={work.name} disabled={pending || busy || uncertain || work.savedId !== null} onChange={event => updateDraft(work.key, 'name', event.target.value)} autoFocus/></label>
                  <label>Количество<input type="number" min="0.01" step="0.01" value={work.quantity} disabled={pending || busy || uncertain || work.savedId !== null} onChange={event => updateDraft(work.key, 'quantity', event.target.value)}/></label>
                  <label>Цена, {order.pricing.currency}<input type="number" min="0" step="0.01" value={work.unit_price} disabled={pending || busy || uncertain || work.savedId !== null} onChange={event => updateDraft(work.key, 'unit_price', event.target.value)}/></label></div>
                <details open={Boolean(work.comment)}><summary>Комментарий к позиции</summary><input maxLength={255} value={work.comment} disabled={pending || busy || uncertain || work.savedId !== null} onChange={event => updateDraft(work.key, 'comment', event.target.value)}/></details>
                <div className="repair-completion-editor-actions"><button type="button" className="repair-completion-primary" disabled={pending || busy || uncertain} onClick={() => {if (!work.name.trim() || !work.quantity || work.unit_price === '') {setStepError('Заполните название, количество и цену работы.'); return} setStepError(''); setEditingDraft(null)}}>Готово</button><button type="button" disabled={pending || busy || uncertain || work.savedId !== null} onClick={() => {setDraftWorks(rows => rows.filter(row => row.key !== work.key)); setEditingDraft(null)}}>Удалить черновик</button></div>
              </div>}
            </div>)}
            {!order.works.length && !draftWorks.length && <p className="repair-completion-empty">Работы пока не добавлены</p>}
            <button type="button" className="repair-work-add-button repair-completion-add" disabled={pending || busy || uncertain} onClick={() => {
              if (!order.actions.work_add.can_add) {setStepError(order.actions.work_add.blocked_reason || 'Добавление работы недоступно по вашим правам.'); return}
              const draft = newDraft(); setStepError(''); setDraftWorks(rows => [...rows, draft]); setEditingDraft(draft.key)
            }}><Plus size={17}/>Добавить работу</button>
            {order.actions.work_add.blocked_reason && <p className="repair-work-blocked">{order.actions.work_add.blocked_reason} Для изменения состава используйте действующий порядок согласования с клиентом.</p>}
          </div>
          <div className="repair-completion-parts">
            <div className="repair-legacy-heading"><span className="repair-completion-icon"><Box size={19}/></span><h3>Запчасти</h3></div>
            {!order.parts_api_url ? <p>Установка деталей недоступна для этого сотрудника.</p>
              : !parts && !partsError ? <p role="status">Загружаем детали заказа…</p> : null}
            {partsError && <p className="repair-action-feedback is-error" role="alert">{partsError}</p>}
            {installedItems.length > 0 && <div className="repair-completion-installed">
              <ul>{installedItems.map(item => <li key={item.id}>{item.name} · #{item.code} · 1 шт.</li>)}</ul>
            </div>}
            {draftParts.length > 0 && <div className="repair-completion-draft">
              <ul>{draftParts.map(item => {
                const saved = installedItems.some(row => row.item_id === item.id)
                return <li key={item.id}><span>{item.name} · #{item.code} · 1 шт. {saved && '· Установлена'}</span>
                  {!saved && <button type="button" aria-label={`Убрать ${item.name}`} title="Убрать" disabled={pending || busy || uncertain}
                    onClick={() => setDraftParts(current => current.filter(row => row.id !== item.id))}><Trash2 size={17}/></button>}</li>
              })}</ul>
            </div>}
            {!installedItems.length && !draftParts.length && !manualParts.length && <p>Запчасти не выбраны</p>}
              <button type="button" className="repair-work-add-button repair-completion-add" disabled={pending || busy || uncertain || Boolean(order.parts_api_url && !parts && !partsError)}
                onClick={() => {
                  if (!parts?.can_manage) {
                    setPartsError(parts?.blocked_reason || (order.parts_api_url ? 'Загрузка деталей не завершена или установка недоступна.' : 'Нет разрешения на установку запчастей в этом ремонте.'))
                    return
                  }
                  setPartsOpen(value => !value); setPartsError('')
                }}><><Plus size={17}/>{partsOpen ? 'Свернуть поиск' : 'Добавить со склада'}</></button>
            {partsOpen && <div className="repair-completion-search">
              <label>Поиск по складу<input type="search" maxLength={120} value={partQuery}
                placeholder="Название или инвентарный код" onChange={event => setPartQuery(event.target.value)}
                disabled={pending || busy || uncertain}/></label>
              {searching && <p role="status">Ищем запчасти…</p>}
              {!searching && !availableGroups.length && !partsError && <p>Доступных деталей не найдено.</p>}
              <ul>{availableGroups.map(group => <li key={group.catalog_id}>
                <div><strong>{group.name}</strong><small>{[group.brand, group.device_model].filter(Boolean).join(' · ') || 'Цифровая техника'} · На складе: {group.available_quantity} шт.</small></div>
                <label>Кол-во<input type="number" min="1" max={group.items.length} step="1"
                  value={partQuantities[group.catalog_id] || 1} disabled={pending || busy || uncertain}
                  onChange={event => setPartQuantities(current => ({...current, [group.catalog_id]: Number(event.target.value)}))}/></label>
                <button type="button" disabled={pending || busy || uncertain} onClick={() => addDraft(group)}>Добавить</button>
              </li>)}</ul>
              {availableGroups.some(group => group.available_quantity > group.items.length) && <small>Поиск показывает первые 30 экземпляров. Для большего количества добавьте следующую партию после обновления поиска.</small>}
            </div>}
            {order.can_record_manual_parts && <ManualPartCosts rows={manualParts} onChange={rows => {setManualParts(rows); setStepError('')}}
              disabled={pending || busy || workBusy || uncertain} currency={order.pricing.currency}/>}
          </div>
          <div className="repair-legacy-total-heading"><span className="repair-completion-icon"><Layers size={19}/></span><h3>Итог</h3></div>
          <p className="repair-completion-intake-price">Стоимость при оформлении: <strong>{order.pricing.initial_price === null ? 'Не указана' : `${order.pricing.initial_price} ${order.pricing.currency}`}</strong></p>
          {!order.pricing.final_price_visible
            ? <p>Итоговая стоимость недоступна по вашим правам. Обратитесь к сотруднику с правом согласования.</p>
            : order.pricing.final_price !== null
            ? <p>Итоговая стоимость уже подтверждена: <strong>{order.pricing.final_price} {order.pricing.currency}</strong>. Повторное подтверждение не требуется.</p>
            : price !== null && <p>{fixedPrice === null ? 'По работам' : 'Согласовано с клиентом'}: <strong>{price} {order.pricing.currency}</strong></p>}
          {order.actions.status.completion.blocked_reason && <p className="repair-work-blocked" role="status">{order.actions.status.completion.blocked_reason}</p>}
          {order.actions.status.completion.warnings.length > 0 && <div className="repair-status-warnings" role="status"><strong>Перед завершением проверьте:</strong><ul>{order.actions.status.completion.warnings.map((item, index) => <li key={index}>{item}</li>)}</ul></div>}
          {order.pricing.initial_price !== null && price !== null && <p className="repair-completion-price-difference">Разница со стоимостью при оформлении: {decimal(price) - decimal(order.pricing.initial_price) > 0 ? '+' : ''}{(decimal(price) - decimal(order.pricing.initial_price)).toFixed(2)} {order.pricing.currency}</p>}
          {freeRepair && <label className="repair-issue-confirm"><input type="checkbox" checked={freeConfirmed} onChange={event => setFreeConfirmed(event.target.checked)} disabled={pending || busy || uncertain}/> Подтверждаю, что ремонт бесплатный и итоговая стоимость составляет 0 {order.pricing.currency}</label>}
          {unfinished.length > 0 && <label>Причина завершения с незавершёнными задачами<textarea required maxLength={200} value={reason} onChange={event => {setReason(event.target.value); if (attempt.current) {attempt.current.statusKey = null; attempt.current.statusRevision = null}}} disabled={pending || busy || uncertain}/></label>}
          {uncertain && <p role="status">Ответ сервера не получен. Повторите отправку с теми же данными и ключами операции.</p>}
          <label className="repair-issue-confirm"><input type="checkbox" checked={confirmed} onChange={event => setConfirmed(event.target.checked)} disabled={pending || busy}/> Подтверждаю завершение ремонта</label>
        </> : <>
          <p>Отмена не подтверждает возврат устройства. Оплаченный ремонт и финансовые обязательства требуют отдельного оформления.</p>
          <label>Причина отказа или отмены<textarea required maxLength={300} value={reason} onChange={event => setReason(event.target.value)} disabled={pending}/></label>
        </>}
        {(error || stepError) && <p className="repair-action-feedback is-error" role="alert">{stepError || error}</p>}
        <div className="repair-finance-footer"><button type="button" onClick={close} disabled={pending || busy || workBusy}>Отмена</button><button type="button" disabled={pending || busy || workBusy || Boolean(editing || deleting) || (isReady ? !confirmed || !hasWork || !validManualPartCosts(manualParts) || (price === null || !order.actions.final_price.completion_url) || (unfinished.length > 0 && !reason.trim()) : !reason.trim())} onClick={submit}>{pending || busy ? 'Сохраняем…' : isReady ? 'Завершить ремонт' : 'Подтвердить отмену'}</button></div>
      </div>
    </div>
  </div>, document.body)
}
