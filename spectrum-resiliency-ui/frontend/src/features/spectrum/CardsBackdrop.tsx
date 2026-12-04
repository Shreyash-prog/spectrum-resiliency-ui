// The cards page background: a slow-motion loop under a veil that keeps every piece of text above 4.5:1 in both themes (the fire nebula in dark mode, the
// sparks-in-clouds loop in light mode). BackgroundVideo picks the framing for the window (portrait small / landscape 1920x1080), plays it for everyone unless the person
// switched Motion off (then only the still frame shows), and pauses it in a hidden tab.
import { useEffect, useState } from 'react'
import { BackgroundVideo } from '@/components/BackgroundVideo'

export function CardsBackdrop() {
  const [dark, setDark] = useState(() => document.documentElement.classList.contains('dark'))
  useEffect(() => {
    const mo = new MutationObserver(() => setDark(document.documentElement.classList.contains('dark')))
    mo.observe(document.documentElement, { attributes: true, attributeFilter: ['class'] })
    return () => mo.disconnect()
  }, [])
  return (
    <div className="ws-bg" aria-hidden="true" data-testid="cards-backdrop">
      <BackgroundVideo name={dark ? 'cards-dark' : 'cards-light'} className="ws-vid on" />
      <div className="ws-veil" />
    </div>
  )
}
