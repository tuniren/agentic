import { memo, useEffect, useMemo, useState } from 'react'
import Markdown from 'react-markdown'
import remarkGfm from 'remark-gfm'
import rehypeHighlight from 'rehype-highlight'
import type { Root } from 'hast'
import Icon from './Icon'
import { headingsFromTree } from '../lib/markdown'
import type { Heading } from '../lib/markdown'

interface Props {
  content: string
  title: string
  onHeadings: (headings: Heading[]) => void
  onLink: (href: string) => void
}

function CodeBlock({ children }: { children?: React.ReactNode }) {
  const [status, setStatus] = useState('复制代码')
  return <div className="code-block">
    <button className="icon-button code-copy" title={status} aria-label={status} onClick={async (event) => {
      const code = event.currentTarget.closest('.code-block')?.querySelector('code')?.textContent ?? ''
      try { await navigator.clipboard.writeText(code); setStatus('已复制') } catch { setStatus('复制失败，请手动复制') }
    }}><Icon name={status === '已复制' ? 'check' : 'copy'} /></button>
    <pre>{children}</pre>
  </div>
}

export default memo(function MarkdownReader({ content, title, onHeadings, onLink }: Props) {
  const displayContent = useMemo(() => {
    const firstLine = content.split('\n', 1)[0]
    return firstLine.startsWith('# ') && firstLine.slice(2).trim() === title.trim() ? content.slice(firstLine.length).trimStart() : content
  }, [content, title])
  const processed = useMemo(() => {
    const headings: Heading[] = []
    const plugin = () => (tree: Root) => { headings.splice(0, headings.length, ...headingsFromTree(tree)) }
    return { headings, plugin }
  }, [displayContent])
  useEffect(() => { onHeadings(processed.headings) }, [processed, onHeadings])

  return <div className="markdown-body">
    <Markdown remarkPlugins={[remarkGfm]} rehypePlugins={[[rehypeHighlight, { detect: false, ignoreMissing: true }], processed.plugin]}
      components={{
        pre: CodeBlock,
        a: ({ href, children, ...props }) => {
          const external = /^(https?:|mailto:)/i.test(href ?? '')
          return <a {...props} href={href} target={external ? '_blank' : undefined} rel={external ? 'noopener noreferrer' : undefined}
            onClick={(event) => { if (href && !external) { event.preventDefault(); onLink(href) } }}>{children}</a>
        },
        table: ({ children }) => <div className="table-scroll"><table>{children}</table></div>,
        img: ({ src, alt }) => <img src={src} alt={alt ?? ''} loading="lazy" referrerPolicy="no-referrer" />,
      }}
    >{displayContent}</Markdown>
  </div>
})
