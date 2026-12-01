import type { BaselineComparison, ModelEvaluation } from '@/types';
import { cn } from '@/utils/cn';
import { formatPercent } from '@/utils/format';

/** EfficientNetB3 next to the baseline from baseline_model.py, both measured on the same test images. */
export function BaselineTable({ evaluation, baseline }: { evaluation: ModelEvaluation; baseline: BaselineComparison }) {
  const wrong = evaluation.confusion_matrix.matrix.reduce(
    (sum, row, actual) => sum + row.reduce((rowSum, count, predicted) => rowSum + (actual === predicted ? 0 : count), 0),
    0,
  );
  const rows = [
    ...baseline.baselines.map((item) => ({ ...item, main: false })),
    { ...evaluation, name: 'EfficientNetB3', description: 'Model used by this system', wrong, main: true },
  ];

  return (
    <div className="overflow-x-auto" data-testid="baseline-table">
      <table className="w-full min-w-[640px] text-left">
        <thead>
          <tr className="border-y border-line bg-surface-alt text-xs font-semibold uppercase tracking-wider text-ink-faint">
            <th scope="col" className="px-4 py-3 sm:px-6">Model</th>
            <th scope="col" className="px-4 py-3">Accuracy</th>
            <th scope="col" className="px-4 py-3">Precision</th>
            <th scope="col" className="px-4 py-3">Recall</th>
            <th scope="col" className="px-4 py-3">F1-Score</th>
            <th scope="col" className="px-4 py-3 pr-4 text-right sm:pr-6">Wrong</th>
          </tr>
        </thead>
        <tbody className="divide-y divide-line">
          {rows.map((row) => (
            <tr key={row.name} className={cn('transition-colors hover:bg-surface-alt', row.main && 'bg-subtle/50 font-semibold')}>
              <th scope="row" className="px-4 py-3 text-left text-sm font-semibold text-ink sm:px-6">
                {row.name}
                <span className="block text-xs font-normal text-ink-faint">{row.description}</span>
              </th>
              <td className="tabular px-4 py-3 text-sm text-ink">{formatPercent(row.testing_accuracy)}</td>
              <td className="tabular px-4 py-3 text-sm text-ink">{formatPercent(row.precision)}</td>
              <td className="tabular px-4 py-3 text-sm text-ink">{formatPercent(row.recall)}</td>
              <td className="tabular px-4 py-3 text-sm text-ink">{formatPercent(row.f1_score)}</td>
              <td className="tabular px-4 py-3 pr-4 text-right text-sm text-ink sm:pr-6">{row.wrong}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
