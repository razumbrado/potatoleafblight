import type { ReactNode } from 'react';
import { ClipboardList, Lightbulb } from 'lucide-react';
import { Card, CardHeader } from '@/components/ui/Card';
import type { ModelEvaluation, ModelInfo } from '@/types';
import { formatPercent } from '@/utils/format';

function Section({ title, children }: { title: string; children: ReactNode }) {
  return (
    <section className="mt-5 first-of-type:mt-0">
      <h4 className="text-sm font-bold text-ink">{title}</h4>
      <ul className="mt-2 list-disc space-y-2 pl-5 text-sm leading-relaxed text-ink-muted">{children}</ul>
    </section>
  );
}

/** Interpretation and conclusion. Every number and comparison comes from the loaded results, so it stays correct after retraining. */
export function ResultsDiscussion({ evaluation, info }: { evaluation: ModelEvaluation; info: ModelInfo }) {
  const { dataset, baseline, training_history: history, confusion_matrix: cm } = evaluation;
  const total = dataset.testing_images;
  const correct = cm.matrix.reduce((sum, row, index) => sum + row[index], 0);
  const gap = evaluation.training_accuracy - evaluation.testing_accuracy;
  const conflicts = dataset.label_conflicts?.length ?? 0;
  const guard = info.leaf_guard;

  const [initial, fineTuned] = history?.stages ?? [];
  const best = baseline?.baselines[0];
  const difference = best ? evaluation.testing_accuracy - best.testing_accuracy : 0;

  return (
    <div className="grid gap-5 lg:grid-cols-2">
      <Card className="min-w-0" data-testid="interpretation">
        <CardHeader title="Interpretation and Conclusion" icon={<Lightbulb />} />
        <Section title="Interpretation">
          <li>
            The model classified {correct} of {total} test images correctly. It labeled {cm.matrix[0][1]} {cm.labels[0]} image(s) as{' '}
            {cm.labels[1]}, and {cm.matrix[1][0]} {cm.labels[1]} image(s) as {cm.labels[0]}.
          </li>
          {initial && fineTuned && (
            <li>
              The lowest validation loss was {initial.best_val_loss.toFixed(4)} in initial training and{' '}
              {fineTuned.best_val_loss.toFixed(4)} in fine-tuning.{' '}
              {fineTuned.best_val_loss < initial.best_val_loss
                ? 'Fine-tuning improved the model, so the fine-tuned version is used.'
                : 'Fine-tuning did not improve the model, so the version from initial training is used.'}
            </li>
          )}
          <li>
            Training accuracy ({formatPercent(evaluation.training_accuracy)}, without augmentation) is{' '}
            {gap > 0 ? `${(gap * 100).toFixed(2)} percentage points higher than` : 'not higher than'} test accuracy. A large gap
            would suggest overfitting.
          </li>
          {best && (
            <li>
              The baseline, {best.name}, made {best.wrong} errors on the same test images. EfficientNetB3 made {total - correct}.
              Only EfficientNetB3 was correct on {best.only_efficientnetb3_correct} image(s), and only the baseline on{' '}
              {best.only_baseline_correct} (McNemar p {best.mcnemar_p_value < 0.001 ? '< 0.001' : `= ${best.mcnemar_p_value.toFixed(3)}`}; approximate, because some test images show
              the same leaf).
            </li>
          )}
        </Section>
        <Section title="Conclusion">
          <li>
            On this test set, EfficientNetB3 reached {formatPercent(evaluation.testing_accuracy)} accuracy in telling Early Blight from
            Late Blight.
            {best &&
              (difference > 0
                ? ` This is ${(difference * 100).toFixed(2)} percentage points higher than the ${best.name}.`
                : difference === 0
                  ? ` This is the same as the ${best.name}.`
                  : ` The ${best.name} was ${(-difference * 100).toFixed(2)} percentage points higher.`)}
          </li>
          <li>This supports its use as a decision aid for similar photos. It does not replace diagnosis by a plant expert.</li>
        </Section>
      </Card>

      <Card className="min-w-0" data-testid="limitations">
        <CardHeader title="Limitations and Recommendations" icon={<ClipboardList />} />
        <Section title="Limitations">
          <li>There are only two classes. Healthy leaves and other diseases may still be labeled as one of them.</li>
          <li>
            All photos come from one dataset, and the test set has only {total} images. Results may differ for other places, potato
            varieties, or cameras.
          </li>
          <li>
            These test images were also used to check an earlier version of the model, so they are no longer a completely new test.
            The model and its two-view prediction were chosen using validation results.
          </li>
          <li>Some photos of the same leaf may not have been detected, so some data leakage is still possible.</li>
          {conflicts > 0 && (
            <li>{conflicts} pairs of related photos have different labels. Some labels in the dataset may be wrong.</li>
          )}
          {guard && (
            <li>
              These metrics do not include the leaf check, which wrongly rejected {guard.test_images_rejected} of {guard.test_images}{' '}
              test images.
            </li>
          )}
          <li>High confidence does not guarantee a correct prediction.</li>
        </Section>
        <Section title="Recommendations">
          <li>Use new photos from local farms as a new test set, with labels confirmed by a plant expert.</li>
          <li>Add healthy leaves and other potato leaf diseases as classes.</li>
          {conflicts > 0 && <li>Ask a plant expert to check the conflicting labels, then train the model again.</li>}
          <li>Add more Early Blight and Late Blight photos that are hard to tell apart.</li>
        </Section>
      </Card>
    </div>
  );
}
