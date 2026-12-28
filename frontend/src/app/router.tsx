import type { ComponentType } from 'react'
import type { RouteObject } from 'react-router'
import { Loading } from '../components/ui'
import { shortId } from '../lib/format'
import { AppShell, type RouteHandle } from './AppShell'
import { RouteError } from './RouteError'

type Module = { default: ComponentType }
const page = (load: () => Promise<Module>) => async () => ({
  Component: (await load()).default,
})

const h = (handle: RouteHandle) => handle

/** Route table shared by the browser router and the tests' memory router. */
export const routes: RouteObject[] = [
  {
    element: <AppShell />,
    errorElement: <RouteError />,
    // Shown while the first lazy page loads.
    hydrateFallbackElement: (
      <div className="p-6">
        <Loading label="Loading JUDGE…" />
      </div>
    ),
    handle: h({ crumb: 'Dashboard' }),
    children: [
      {
        index: true,
        lazy: page(() => import('../features/dashboard/DashboardPage')),
      },
      {
        path: 'cases',
        handle: h({ crumb: 'Cases' }),
        children: [
          {
            index: true,
            lazy: page(() => import('../features/cases/CasesPage')),
          },
          {
            path: 'new',
            handle: h({ crumb: 'New case' }),
            lazy: page(() => import('../features/cases/NewCasePage')),
          },
          {
            path: ':caseId',
            handle: h({ crumb: (p) => `Case ${shortId(p.caseId)}` }),
            children: [
              {
                index: true,
                lazy: page(() => import('../features/cases/CaseDetailPage')),
              },
              {
                path: 'revisions/:revisionId',
                handle: h({
                  crumb: (p) => `Revision ${shortId(p.revisionId)}`,
                }),
                lazy: page(() => import('../features/cases/RevisionPage')),
              },
              {
                path: 'runs/new',
                handle: h({ crumb: 'Configure run' }),
                lazy: page(() => import('../features/runs/NewRunPage')),
              },
            ],
          },
        ],
      },
      {
        path: 'runs',
        handle: h({ crumb: 'Runs' }),
        children: [
          {
            index: true,
            lazy: page(() => import('../features/runs/RunsPage')),
          },
          {
            path: 'compare',
            handle: h({ crumb: 'Compare runs' }),
            lazy: page(() => import('../features/runs/ComparePage')),
          },
          {
            path: ':runId',
            handle: h({ crumb: (p) => `Run ${shortId(p.runId)}` }),
            children: [
              {
                index: true,
                lazy: page(() => import('../features/courtroom/CourtroomPage')),
              },
              {
                path: 'report',
                handle: h({ crumb: 'Report' }),
                lazy: page(() => import('../features/runs/ReportPage')),
              },
            ],
          },
        ],
      },
      {
        path: 'legislation',
        handle: h({ crumb: 'Legal library' }),
        lazy: page(() => import('../features/legislation/LegislationPage')),
      },
      {
        path: 'evaluation',
        handle: h({ crumb: 'Evaluation' }),
        children: [
          {
            index: true,
            lazy: page(() => import('../features/evaluation/EvaluationPage')),
          },
          {
            path: 'datasets',
            handle: h({ crumb: 'Datasets' }),
            children: [
              {
                index: true,
                lazy: page(() => import('../features/evaluation/DatasetsPage')),
              },
              {
                path: ':datasetId',
                handle: h({ crumb: (p) => p.datasetId ?? 'Dataset' }),
                lazy: page(
                  () => import('../features/evaluation/DatasetDetailPage'),
                ),
              },
            ],
          },
          {
            path: 'experiments',
            handle: h({ crumb: 'Experiments' }),
            children: [
              {
                index: true,
                lazy: page(
                  () => import('../features/evaluation/ExperimentsPage'),
                ),
              },
              {
                path: 'new',
                handle: h({ crumb: 'Plan an experiment' }),
                lazy: page(
                  () => import('../features/evaluation/NewExperimentPage'),
                ),
              },
              {
                path: ':experimentId',
                handle: h({
                  crumb: (p) => `Experiment ${shortId(p.experimentId)}`,
                }),
                children: [
                  {
                    index: true,
                    lazy: page(
                      () =>
                        import('../features/evaluation/ExperimentDetailPage'),
                    ),
                  },
                  {
                    path: 'results',
                    handle: h({ crumb: 'Results' }),
                    lazy: page(
                      () => import('../features/evaluation/ResultsPage'),
                    ),
                  },
                ],
              },
            ],
          },
          {
            path: 'annotations',
            handle: h({ crumb: 'Annotations' }),
            lazy: page(() => import('../features/evaluation/AnnotationsPage')),
          },
        ],
      },
      {
        path: 'settings',
        handle: h({ crumb: 'Settings and status' }),
        lazy: page(() => import('../features/settings/SettingsPage')),
      },
      {
        path: '*',
        handle: h({ crumb: 'Not found' }),
        lazy: page(() => import('./NotFoundPage')),
      },
    ],
  },
]
