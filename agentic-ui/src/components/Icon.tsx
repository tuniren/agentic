import type { CSSProperties } from 'react'

const paths = {
  user: 'M20 21v-2a7 7 0 0 0-14 0v2 M17 7a5 5 0 1 1-10 0 5 5 0 0 1 10 0',
  logout: 'M9 4H4v16h5 M14 8l4 4-4 4 M8 12h12',
  key: 'M15 13a5 5 0 1 0-4-8 5 5 0 0 0 4 8 M11 13l-8 8 M6 18l-2-2 M9 15l-2-2',
  search: 'm21 21-4.8-4.8 M10.5 18a7.5 7.5 0 1 0 0-15 7.5 7.5 0 0 0 0 15',
  refresh: 'M20 7v5h-5 M4 17v-5h5 M6.1 6.1A8 8 0 0 1 20 12 M4 12a8 8 0 0 0 13.9 5.9',
  file: 'M14 3H5v18h14V8z M14 3v6h5 M8 13h8 M8 17h6',
  folder: 'M3 6h6l2 3h10v11H3z',
  chart: 'M4 3v18h17 M8 16v-5 M13 16V6 M18 16v-8',
  close: 'm6 6 12 12 M18 6 6 18',
  copy: 'M9 9h12v12H9z M15 9V3H3v12h6',
  download: 'M12 3v12 m-5-5 5 5 5-5 M4 16v5h16v-5',
  collapse: 'M3 4h18v16H3z M8 4v16 m8-12-4 4 4 4',
  expand: 'M3 4h18v16H3z M8 4v16 m4-12 4 4-4 4',
  down: 'm6 9 6 6 6-6',
  up: 'm6 15 6-6 6 6',
  left: 'm15 6-6 6 6 6',
  right: 'm9 6 6 6-6 6',
  sort: 'm8 3-4 4h8z m0 18-4-4h8z',
  check: 'm4 12 5 5L20 6',
} satisfies Record<string, string>

export default function Icon({ name, className = '', style }: { name: keyof typeof paths; className?: string; style?: CSSProperties }) {
  return <svg className={`icon ${className}`} style={style} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"><path d={paths[name]} /></svg>
}
