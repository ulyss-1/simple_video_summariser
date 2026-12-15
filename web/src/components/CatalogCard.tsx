import type { ReactNode } from "react";

/**
 * One row of the channel catalog or the playlist import as a stacked card, used
 * below 640 px (#466 item 5; the table is unchanged from there up). The select box
 * and the title are the heading line, then a `<dl>` of label over value. The row
 * classes (`catalog-row--*`) are the table row's, so the zebra, selected, known and
 * failed styling carries over; the states are also written in the values.
 */
export function CatalogCard({
  name,
  href,
  checked,
  disabled,
  rowClass,
  onToggle,
  facts,
}: {
  name: string;
  href: string | null;
  checked: boolean;
  disabled: boolean;
  rowClass: string;
  onToggle: () => void;
  facts: readonly { label: string; value: ReactNode }[];
}) {
  return (
    <li className={`catalog__card ${rowClass}`}>
      <div className="catalog__head">
        <label className="catalog__select">
          <input
            type="checkbox"
            aria-label={`Select ${name}`}
            checked={checked}
            disabled={disabled}
            onChange={onToggle}
          />
        </label>
        {href === null ? (
          <span className="catalog__title">{name}</span>
        ) : (
          <a
            className="catalog__title"
            href={href}
            target="_blank"
            rel="noopener noreferrer"
          >
            {name}
          </a>
        )}
      </div>
      <dl className="catalog__facts">
        {facts.map((fact) => (
          <div key={fact.label} className="catalog__fact">
            <dt>{fact.label}</dt>
            <dd>{fact.value}</dd>
          </div>
        ))}
      </dl>
    </li>
  );
}

/** The labelled region of the narrow list: no `tabIndex`, nothing scrolls sideways. */
export function CatalogCards({
  label,
  children,
}: {
  label: string;
  children: ReactNode;
}) {
  return (
    <div className="card card--flush" role="region" aria-label={label}>
      <ul className="catalog__cards">{children}</ul>
    </div>
  );
}
