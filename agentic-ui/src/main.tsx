import React from 'react'
import ReactDOM from 'react-dom/client'
import AuthGate from './components/AuthGate'
import 'highlight.js/styles/github.css'
import './styles.css'

ReactDOM.createRoot(document.getElementById('root')!).render(<React.StrictMode><AuthGate /></React.StrictMode>)
