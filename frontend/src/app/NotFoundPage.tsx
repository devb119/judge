import { LinkButton, PageHeader } from '../components/ui'

export default function NotFoundPage() {
  return (
    <div>
      <PageHeader
        title="Page not found"
        description="This address does not match a JUDGE page."
      />
      <LinkButton to="/" variant="primary">
        Go to the dashboard
      </LinkButton>
    </div>
  )
}
