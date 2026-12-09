import {
  Boxes,
  BrainCircuit,
  ClipboardCheck,
  ChartNoAxesCombined,
  FlaskConical,
  LayoutDashboard,
  PackageSearch,
  Presentation,
  Settings,
  ShoppingCart,
  TrendingDown,
  Truck,
  type LucideIcon,
} from 'lucide-react'

export interface NavigationItem {
  label: string
  to: string
  icon: LucideIcon
}

export const navigationItems: NavigationItem[] = [
  { label: 'Overview', to: '/', icon: LayoutDashboard },
  { label: 'Demo Center', to: '/demo-center', icon: Presentation },
  { label: 'Inventory Intelligence', to: '/inventory', icon: Boxes },
  { label: 'Stockout Prediction', to: '/stockouts', icon: TrendingDown },
  { label: 'Expiry Intelligence', to: '/expiry', icon: PackageSearch },
  { label: 'Stock Rescue Network', to: '/transfers', icon: Truck },
  { label: 'Transfer Approvals', to: '/transfer-approvals', icon: ClipboardCheck },
  { label: 'Evaluation Lab', to: '/evaluation-lab', icon: ChartNoAxesCombined },
  { label: 'Procurement Center', to: '/procurement', icon: ShoppingCart },
  { label: 'CrisisLab', to: '/crisis-lab', icon: FlaskConical },
  { label: 'AI Decision Intelligence', to: '/assistant', icon: BrainCircuit },
  { label: 'Settings', to: '/settings', icon: Settings },
]
