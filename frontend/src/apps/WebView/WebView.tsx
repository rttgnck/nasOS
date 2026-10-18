import { useRef } from 'react'
import { RotateCw } from 'lucide-react'

interface WebViewProps {
  url: string
}

/** Shows an installed app's own web page (e.g. Samedia admin) inside a nasOS window. */
export function WebView({ url }: WebViewProps) {
  const frameRef = useRef<HTMLIFrameElement>(null)

  const reload = () => {
    if (frameRef.current) frameRef.current.src = url
  }

  return (
    <div className="wv-root">
      <div className="wv-toolbar">
        <button className="dk-btn-sm" onClick={reload} title="Reload">
          <RotateCw size={14} />
        </button>
        <span className="wv-url">{url}</span>
      </div>
      <iframe ref={frameRef} className="wv-frame" src={url} title={url} />
    </div>
  )
}
