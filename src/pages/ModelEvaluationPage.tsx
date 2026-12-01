import { useCallback, useEffect, useState, type ReactNode } from 'react';
import {
  BarChart3,
  BrainCircuit,
  Crosshair,
  Grid2x2,
  LineChart as LineChartIcon,
  RefreshCw,
  Scale,
  ServerCrash,
  Sigma,
  Table2,
  Target,
  Terminal,
  TrendingDown,
} from 'lucide-react';
import { PageHeader } from '@/components/common/PageHeader';
import { ChartLegend } from '@/components/analytics/ChartParts';
import { BaselineTable } from '@/components/evaluation/BaselineTable';
import { ConfusionMatrix } from '@/components/evaluation/ConfusionMatrix';
import { DatasetChart } from '@/components/evaluation/DatasetChart';
import { ResultsDiscussion } from '@/components/evaluation/ResultsDiscussion';
import { CurveLegend, TrainingCurveChart } from '@/components/evaluation/TrainingCurveChart';
import { Button } from '@/components/ui/Button';
import { Card, CardHeader } from '@/components/ui/Card';
import { EmptyState } from '@/components/ui/EmptyState';
import { Skeleton } from '@/components/ui/Skeleton';
import { ApiError, api } from '@/services/api';
import type { ClassMetrics, ModelEvaluation, ModelInfo } from '@/types';
import { cn } from '@/utils/cn';
import { formatDateTime, formatPercent, getErrorMessage } from '@/utils/format';

type LoadState =
  | { kind: 'loading' }
  | { kind: 'ready'; evaluation: ModelEvaluation; info: ModelInfo }
  | { kind: 'untrained'; message: string }
  | { kind: 'error'; message: string };

function MetricCard({ label, value, caption, icon }: { label: string; value: number; caption: string; icon: ReactNode }) {
  return (
    <Card interactive className="flex flex-col">
      <div className="flex items-start justify-between gap-3">
        <p className="text-sm font-semibold text-pine-800/70 dark:text-ink-muted">{label}</p>
        <span className="flex h-10 w-10 shrink-0 items-center justify-center rounded-[14px] bg-pine-100 text-pine-700 dark:bg-subtle dark:text-pine-300 [&>svg]:h-5 [&>svg]:w-5">{icon}</span>
      </div>
      <p className="tabular mt-2 text-3xl font-extrabold tracking-[-0.02em] text-pine-900 sm:text-4xl dark:text-ink" data-testid={`metric-${label.toLowerCase().replace(/\s+/g, '-')}`}>
        {formatPercent(value)}
      </p>
      <p className="mt-1.5 text-xs text-ink-faint">{caption}</p>
    </Card>
  );
}

function InfoRow({ label, value }: { label: string; value: ReactNode }) {
  return (
    <div className="flex flex-wrap items-baseline justify-between gap-x-6 gap-y-1 py-3">
      <dt className="text-sm text-ink-muted">{label}</dt>
      <dd className="min-w-0 break-words text-right text-sm font-semibold text-ink">{value}</dd>
    </div>
  );
}

function ReportRow({ name, metrics, emphasis }: { name: string; metrics: ClassMetrics; emphasis?: boolean }) {
  return (
    <tr className={cn('transition-colors hover:bg-surface-alt', emphasis && 'font-semibold')}>
      <th scope="row" className="whitespace-nowrap px-4 py-3 text-left text-sm font-semibold text-ink sm:px-6">
        {name}
      </th>
      <td className="tabular px-4 py-3 text-sm text-ink">{formatPercent(metrics.precision)}</td>
      <td className="tabular px-4 py-3 text-sm text-ink">{formatPercent(metrics.recall)}</td>
      <td className="tabular px-4 py-3 text-sm text-ink">{formatPercent(metrics.f1_score)}</td>
      <td className="tabular px-4 py-3 pr-4 text-right text-sm text-ink sm:pr-6">{metrics.support.toLocaleString()}</td>
    </tr>
  );
}

function LoadingSkeleton() {
  return (
    <div className="space-y-5" role="status" aria-label="Loading model evaluation">
      <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-4">
        {Array.from({ length: 4 }).map((_, index) => (
          <Skeleton key={index} className="h-[132px] rounded-2xl" />
        ))}
      </div>
      <div className="grid gap-5 lg:grid-cols-2">
        <Skeleton className="h-[360px] rounded-2xl" />
        <Skeleton className="h-[360px] rounded-2xl" />
      </div>
    </div>
  );
}

export function ModelEvaluationPage() {
  const [state, setState] = useState<LoadState>({ kind: 'loading' });

  const load = useCallback(async () => {
    setState({ kind: 'loading' });
    try {
      const [evaluation, info] = await Promise.all([api.evaluation(), api.modelInfo()]);
      setState({ kind: 'ready', evaluation, info });
    } catch (cause) {
      const message = getErrorMessage(cause, 'The model evaluation could not be loaded.');
      setState(cause instanceof ApiError && cause.modelNotTrained ? { kind: 'untrained', message } : { kind: 'error', message });
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  const refreshButton = (
    <Button variant="outline" onClick={() => void load()} disabled={state.kind === 'loading'} icon={<RefreshCw className={cn('h-4 w-4', state.kind === 'loading' && 'animate-spin')} />}>
      Refresh
    </Button>
  );

  return (
    <div>
      <PageHeader
        eyebrow="EfficientNetB3"
        title="Model Evaluation"
        description="How the trained classifier performed on images it never saw during training. Every value is loaded live from the Python backend."
        actions={refreshButton}
      />

      {state.kind === 'loading' && <LoadingSkeleton />}

      {state.kind === 'error' && (
        <Card padded={false}>
          <EmptyState
            icon={
              <span className="flex h-16 w-16 items-center justify-center rounded-2xl bg-danger-soft text-danger">
                <ServerCrash className="h-8 w-8" aria-hidden />
              </span>
            }
            title="Model server unavailable"
            description={state.message}
            action={
              <Button onClick={() => void load()} icon={<RefreshCw className="h-4 w-4" />}>
                Try again
              </Button>
            }
          />
        </Card>
      )}

      {state.kind === 'untrained' && (
        <Card padded={false}>
          <EmptyState
            title="The model has not been trained yet"
            description="Evaluation results appear here after EfficientNetB3 is trained on your dataset. Nothing is shown until real results exist."
            action={
              <div className="w-full max-w-lg rounded-2xl border border-line bg-surface-alt p-4 text-left">
                <p className="flex items-center gap-2 text-sm font-semibold text-ink">
                  <Terminal className="h-4 w-4 text-accent" aria-hidden />
                  Train the model
                </p>
                <ol className="mt-2 list-decimal space-y-1 pl-5 text-sm text-ink-muted">
                  <li>
                    Put images in <code className="font-mono text-xs text-ink">backend/dataset/Early_Blight/</code> and{' '}
                    <code className="font-mono text-xs text-ink">backend/dataset/Late_Blight/</code>
                  </li>
                  <li>
                    Run <code className="font-mono text-xs text-ink">dataset_preparation.py</code>,{' '}
                    <code className="font-mono text-xs text-ink">train_model.py</code>,{' '}
                    <code className="font-mono text-xs text-ink">evaluate_model.py</code> and{' '}
                    <code className="font-mono text-xs text-ink">export_model.py</code> with Python, in this order, inside <code className="font-mono text-xs text-ink">backend/</code>
                  </li>
                  <li>Click Refresh</li>
                </ol>
              </div>
            }
          />
        </Card>
      )}

      {state.kind === 'ready' && <EvaluationContent evaluation={state.evaluation} info={state.info} />}
    </div>
  );
}

function EvaluationContent({ evaluation, info }: { evaluation: ModelEvaluation; info: ModelInfo }) {
  const { dataset, classification_report: report, confusion_matrix: cm, positive_class: positive } = evaluation;
  const testCaption = `On ${dataset.testing_images.toLocaleString()} held-out test images`;
  const { training_history: history, baseline } = evaluation;
  const selected = history?.stages.find((stage) => stage.name === history.selected_stage);
  const selectedEpoch = history && selected ? selected.best_epoch + (selected === history.stages[0] ? 0 : history.stages[0].epochs_run) : null;
  const curveNote = 'One view per image. Only training values include augmentation and dropout.';

  return (
    <div className="space-y-5">
      <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-4">
        <MetricCard label="Testing Accuracy" value={evaluation.testing_accuracy} caption={testCaption} icon={<Target />} />
        <MetricCard label="Precision" value={evaluation.precision} caption={`Positive class: ${positive}`} icon={<Crosshair />} />
        <MetricCard label="Recall" value={evaluation.recall} caption={`Positive class: ${positive}`} icon={<Scale />} />
        <MetricCard label="F1-Score" value={evaluation.f1_score} caption={`Positive class: ${positive}`} icon={<Sigma />} />
      </div>

      <div className="grid gap-5 lg:grid-cols-[minmax(0,5fr)_minmax(0,7fr)]">
        <Card className="min-w-0">
          <CardHeader title="Confusion Matrix" description={`${testCaption} · rows = actual, columns = predicted`} icon={<Grid2x2 />} />
          <ConfusionMatrix labels={cm.labels} matrix={cm.matrix} />
        </Card>

        <Card padded={false} className="flex min-w-0 flex-col overflow-hidden">
          <div className="p-5 pb-0 sm:p-6 sm:pb-0">
            <CardHeader title="Classification Report" description={`scikit-learn classification_report · ${testCaption.toLowerCase()}`} icon={<Table2 />} />
          </div>
          <div className="flex-1 overflow-x-auto">
            <table className="h-full w-full min-w-[520px] text-left">
              <thead>
                <tr className="border-y border-line bg-surface-alt text-xs font-semibold uppercase tracking-wider text-ink-faint">
                  <th scope="col" className="px-4 py-3 sm:px-6">Disease class</th>
                  <th scope="col" className="px-4 py-3">Precision</th>
                  <th scope="col" className="px-4 py-3">Recall</th>
                  <th scope="col" className="px-4 py-3">F1-Score</th>
                  <th scope="col" className="px-4 py-3 pr-4 text-right sm:pr-6">Support</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-line">
                {evaluation.classes.map((name) => (
                  <ReportRow key={name} name={name} metrics={report.per_class[name]} />
                ))}
              </tbody>
            </table>
          </div>
        </Card>
      </div>

      {history && (
        <div className="grid gap-5 lg:grid-cols-2">
          <Card className="min-w-0">
            <CardHeader title="Training and Validation Accuracy" description={curveNote} icon={<LineChartIcon />} action={<CurveLegend />} />
            <TrainingCurveChart history={history} metric="accuracy" />
          </Card>
          <Card className="min-w-0">
            <CardHeader
              title="Training and Validation Loss"
              description={selectedEpoch ? `One view per image. Lowest validation loss at epoch ${selectedEpoch}; that version is used.` : curveNote}
              icon={<TrendingDown />}
              action={<CurveLegend />}
            />
            <TrainingCurveChart history={history} metric="loss" />
          </Card>
        </div>
      )}

      {baseline && (
        <Card padded={false} className="min-w-0 overflow-hidden">
          <div className="p-5 pb-0 sm:p-6 sm:pb-0">
            <CardHeader
              title="Baseline Comparison"
              description={`Same data split and ${baseline.test_images.toLocaleString()} test images. The baseline is for comparison only. Precision, recall and F1: ${baseline.positive_class}.`}
              icon={<Scale />}
            />
          </div>
          <BaselineTable evaluation={evaluation} baseline={baseline} />
        </Card>
      )}

      <div className="grid gap-5 lg:grid-cols-[minmax(0,7fr)_minmax(0,5fr)]">
        <Card className="min-w-0">
          <CardHeader
            title="Dataset Distribution"
            description={`${dataset.total_images.toLocaleString()} images (${dataset.class_distribution['Early Blight'].toLocaleString()} Early, ${dataset.class_distribution['Late Blight'].toLocaleString()} Late) · stratified ${Math.round(info.train_test_split.train * 100)} / ${Math.round(info.train_test_split.validation * 100)} / ${Math.round(info.train_test_split.test * 100)} split`}
            icon={<BarChart3 />}
            action={<ChartLegend />}
          />
          <DatasetChart dataset={dataset} />
          <p className="mt-4 text-xs leading-relaxed text-ink-faint">
            {dataset.duplicate_groups > 0
              ? `${dataset.images_in_duplicate_groups} images share a leaf with another photo (${dataset.duplicate_groups} groups); each group was kept in one split.`
              : 'No photos of the same leaf were found, so every image was split independently.'}
            {dataset.rejected_files > 0 && ` ${dataset.rejected_files} unreadable file(s) were skipped.`}
            {dataset.augmented_training_rows
              ? ` Training also used ${dataset.augmented_training_rows.toLocaleString()} augmented copies of the training images (zoom, lighting, background); test images were never augmented for the metrics above.`
              : ''}
          </p>
        </Card>

        <Card className="min-w-0">
          <CardHeader title="Model Information" description="From backend/models/model_info.json" icon={<BrainCircuit />} />
          <dl className="divide-y divide-line">
            <InfoRow label="Algorithm" value={info.algorithm} />
            <InfoRow label="Implementation" value={info.implementation} />
            <InfoRow label="Model version" value={<span className="font-mono text-xs">{info.model_version}</span>} />
            <InfoRow label="Training date" value={formatDateTime(info.training_date)} />
            <InfoRow label="Input size" value={`${info.image_size} × ${info.image_size} × 3`} />
            {info.prediction_views && (
              <InfoRow
                label="Prediction views"
                value={info.prediction_views.map((share) => (share === 1 ? 'Full image' : `${Math.round(share * 100)}% center crop`)).join(' + ')}
              />
            )}
            <InfoRow label="Initial training" value={`${info.epochs.initial_training.run} of max ${info.epochs.initial_training.max} epochs`} />
            <InfoRow label="Fine-tuning" value={`${info.epochs.fine_tuning.run} of max ${info.epochs.fine_tuning.max} epochs`} />
          </dl>
        </Card>
      </div>

      <ResultsDiscussion evaluation={evaluation} info={info} />
    </div>
  );
}
