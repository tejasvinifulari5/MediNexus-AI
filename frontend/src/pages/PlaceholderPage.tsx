import { PageHeader } from '../components/PageHeader'
import { SectionCard } from '../components/SectionCard'
import { EmptyState } from '../components/States'

interface PlaceholderPageProps {
  title: string
  description: string
}

export function PlaceholderPage({ title, description }: PlaceholderPageProps) {
  return (
    <div className="mx-auto max-w-[1480px] space-y-6">
      <PageHeader title={title} description={description} />
      <SectionCard title="Module foundation" description="This phase establishes navigation and data integration; module workflows remain separate.">
        <EmptyState
          title="No module data connected yet"
          description="This page is ready for the module-specific API and visualizations to be implemented in the next phase."
        />
      </SectionCard>
    </div>
  )
}
