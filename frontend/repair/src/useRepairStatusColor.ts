import {useEffect, useState} from 'react'

export type StatusRow = {id: string; name: string; system_state: string; color: string; is_system: boolean}

/** Read the organization's existing status palette without changing the order API. */
export function useRepairStatusPalette(detailUrl: string) {
  const [statuses, setStatuses] = useState<StatusRow[]>([])

  useEffect(() => {
    const controller = new AbortController()
    const url = detailUrl.replace(/\/orders\/\d+\/$/, '/statuses/')
    if (url === detailUrl) return
    fetch(url, {credentials: 'same-origin', signal: controller.signal, headers: {Accept: 'application/json'}})
      .then(response => response.ok ? response.json() as Promise<{statuses: StatusRow[]}> : Promise.reject())
      .then(data => setStatuses(data.statuses))
      .catch(() => {if (!controller.signal.aborted) setStatuses([])})
    return () => controller.abort()
  }, [detailUrl])

  return statuses
}

export function repairStatusColor(statuses: StatusRow[], systemState: string | undefined, label: string | undefined, id?: string) {
  const matching = (id && statuses.find(row => row.id === id))
    || statuses.find(row => row.system_state === systemState && row.name === label)
    || statuses.find(row => row.system_state === systemState && row.is_system)
  return matching && /^#[0-9a-fA-F]{6}$/.test(matching.color) ? matching.color : null
}

export default function useRepairStatusColor(detailUrl: string, systemState: string | undefined, label: string | undefined) {
  return repairStatusColor(useRepairStatusPalette(detailUrl), systemState, label)
}
