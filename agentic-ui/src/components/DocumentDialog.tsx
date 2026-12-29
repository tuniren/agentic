import { useEffect, useRef } from 'react'
import type { ReactNode } from 'react'
import Icon from './Icon'

export default function DocumentDialog({ open, onClose, children }: { open: boolean; onClose: () => void; children: ReactNode }) {
  const dialog = useRef<HTMLDialogElement>(null)
  useEffect(() => {
    const element = dialog.current!
    if (open && !element.open) element.showModal()
    if (!open && element.open) element.close()
  }, [open])
  return <dialog ref={dialog} className="document-dialog" aria-label="文档详情" onCancel={(event) => { event.preventDefault(); onClose() }} onClick={(event) => { if (event.target === event.currentTarget) onClose() }}>
    <div className="dialog-toolbar"><button className="icon-button" aria-label="关闭" title="关闭" onClick={onClose} autoFocus><Icon name="close" /></button></div>
    {open && children}
  </dialog>
}
