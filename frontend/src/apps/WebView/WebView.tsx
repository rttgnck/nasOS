import { useCallback, useEffect, useRef } from 'react'
import { RotateCw } from 'lucide-react'
import { useThemeStore } from '../../store/themeStore'
import { currentThemeColors, withTheme } from '../DockerManager/webUi'

interface WebViewProps {
  url: string
  /** The page accepts nasOS theme colors (initially via #theme=, live via postMessage) */
  theme?: boolean
}

/** Shows an installed app's own web page (e.g. Samedia admin) inside a nasOS window. */
export function WebView({ url, theme = false }: WebViewProps) {
  const frameRef = useRef<HTMLIFrameElement>(null)
  const src = useRef(theme ? withTheme(url) : url)

  const pushTheme = useCallback(() => {
    if (!theme) return
    frameRef.current?.contentWindow?.postMessage(
      { type: 'samedia:theme', theme: currentThemeColors() },
      new URL(url).origin,
    )
  }, [theme, url])

  // Follow theme changes made while the window is open
  const activeThemeId = useThemeStore((s) => s.activeThemeId)
  const customThemes = useThemeStore((s) => s.customThemes)
  useEffect(() => {
    // applyTheme updates the CSS variables in an effect; read them on the next frame
    const id = requestAnimationFrame(pushTheme)
    return () => cancelAnimationFrame(id)
  }, [activeThemeId, customThemes, pushTheme])

  const reload = () => {
    if (frameRef.current) frameRef.current.src = theme ? withTheme(url) : url
  }

  return (
    <div className="wv-root">
      <div className="wv-toolbar">
        <button className="dk-btn-sm" onClick={reload} title="Reload">
          <RotateCw size={14} />
        </button>
        <span className="wv-url">{url}</span>
      </div>
      <iframe ref={frameRef} className="wv-frame" src={src.current} title={url} onLoad={pushTheme} />
    </div>
  )
}
