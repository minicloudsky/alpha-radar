import { useEffect } from 'react'
import { useNavigate } from 'react-router-dom'

/** Legacy vanilla SPA used `#/rec` etc. Map hash routes once on boot. */
export function HashRedirect() {
  const nav = useNavigate()
  useEffect(() => {
    const raw = (location.hash || '').replace(/^#\/?/, '').trim()
    if (!raw) return
    const path = raw.split('?')[0]
    const allowed = new Set(['', 'dash', 'rec', 'universe', 'detail', 'spot', 'portfolio', 'sync'])
    const first = path.split('/')[0] || ''
    if (!allowed.has(first) && !path.startsWith('detail/')) return
    const target =
      first === '' || first === 'dash'
        ? '/'
        : first === 'detail'
          ? `/${path}`
          : `/${first}`
    nav(target, { replace: true })
    history.replaceState(null, '', target)
  }, [nav])
  return null
}
