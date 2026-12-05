export function StatusBadge({ status }) {
  const normalized = String(status || 'UNKNOWN').toUpperCase()
  return <span className={`cc-badge cc-badge-${normalized}`}>{normalized}</span>
}

export function SeverityBadge({ severity }) {
  const normalized = String(severity || 'medium').toLowerCase()
  return (
    <span className={`cc-severity cc-severity-${normalized}`}>
      {normalized}
    </span>
  )
}
