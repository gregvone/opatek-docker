import type { Lifecycle } from './cultureTypes';
import './status-choices.css';

type StatusImageName = Lifecycle | 'all' | 'open';

export function StatusImage({ status }: { status: StatusImageName }) {
  return <span className="status-image" data-status={status} aria-hidden="true" />;
}

export function StatusChoices<T extends Lifecycle | ''>({
  label, name, options, labels, value, onChange,
}: {
  label: string;
  name: string;
  options: readonly T[];
  labels: Record<T, string>;
  value?: T;
  onChange?: (status: T) => void;
}) {
  return <div className="status-choices" role="group" aria-label={label}>
    <span className="status-choices-label">{label}</span>
    <div className="status-tiles">
      {options.map(status => <label className="status-choice" key={status}>
        <input type="radio" name={name} value={status} required
          checked={value === undefined ? undefined : value === status}
          onChange={onChange ? () => onChange(status) : undefined} />
        <span className="status-tile">
          <StatusImage status={status || 'all'} />
          <span>{labels[status]}</span>
        </span>
      </label>)}
    </div>
  </div>;
}
