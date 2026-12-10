import {useEffect, useState, type FormEvent} from 'react'

type Attachment = {id: number; name: string; description: string; url: string}

export default function OrderAttachments({apiUrl, csrfToken}: {apiUrl: string; csrfToken: string}) {
  const [items, setItems] = useState<Attachment[]>([])
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const [version, setVersion] = useState(0)
  const url = apiUrl.replace(/\/?$/, '/') + 'attachments/'

  useEffect(() => {
    const controller = new AbortController()
    fetch(url, {signal: controller.signal, credentials: 'same-origin'})
      .then(async response => {
        if (!response.ok) throw new Error('Не удалось загрузить файлы.')
        const data = await response.json() as {items: Attachment[]}
        setItems(data.items)
      }).catch((failure: unknown) => {
        if (!controller.signal.aborted) setError(failure instanceof Error ? failure.message : 'Не удалось загрузить файлы.')
      })
    return () => controller.abort()
  }, [url, version])

  async function upload(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const form = event.currentTarget
    setBusy(true)
    setError('')
    try {
      const response = await fetch(url, {
        method: 'POST', credentials: 'same-origin',
        headers: {'X-CSRFToken': csrfToken}, body: new FormData(form),
      })
      const data = await response.json() as {error?: string}
      if (!response.ok) throw new Error(data.error || 'Не удалось загрузить файл.')
      form.reset()
      setVersion(current => current + 1)
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : 'Не удалось загрузить файл.')
    } finally {
      setBusy(false)
    }
  }

  return <section className="repair-panel">
    <h2>Фотографии и файлы</h2>
    {items.length > 0 && <ul>{items.map(item => <li key={item.id}>
      <a href={item.url}>{item.name}</a>{item.description && <span> — {item.description}</span>}
    </li>)}</ul>}
    <form onSubmit={event => void upload(event)}>
      <label>Файл до 20 МБ <input name="file" type="file" required disabled={busy}/></label>
      <label>Описание <input name="description" type="text" maxLength={255} disabled={busy}/></label>
      <button className="repair-button" type="submit" disabled={busy}>{busy ? 'Загрузка…' : 'Загрузить'}</button>
    </form>
    {error && <p role="alert">{error}</p>}
  </section>
}
