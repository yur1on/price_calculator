import type {ReactNode} from 'react'
import type {LucideIcon} from 'lucide-react'

type Props = {icon: LucideIcon; title: string; description?: string; children?: ReactNode}

export default function WorkspaceHeader({icon: Icon, title, description, children}: Props) {
  return <header className="workspace-header">
    <div className="workspace-header-intro">
      <span className="workspace-header-icon"><Icon size={23} aria-hidden="true"/></span>
      <div className="repair-heading">
        <h1>{title}</h1>
        {description && <p>{description}</p>}
      </div>
    </div>
    {children}
  </header>
}
