import { useState, type InputHTMLAttributes } from "react";

type Props = Omit<
  InputHTMLAttributes<HTMLInputElement>,
  "onChange" | "value" | "id"
> & {
  id: string;
  value: string;
  options: readonly string[];
  onChange: (value: string) => void;
};

export function Combobox({
  id,
  value,
  options,
  onChange,
  disabled,
  ...input
}: Props) {
  const [open, setOpen] = useState(false);
  const [active, setActive] = useState(-1);
  const matches = options.filter((option) =>
    option.toLowerCase().includes(value.trim().toLowerCase()),
  );
  const expanded = !disabled && open && matches.length > 0;
  const listId = id + "-options";
  const optionId = (index: number) => listId + "-" + index;

  function choose(option: string) {
    onChange(option);
    setOpen(false);
    setActive(-1);
  }

  return (
    <div className="combobox">
      <input
        {...input}
        id={id}
        className="input"
        role="combobox"
        autoComplete="off"
        value={value}
        disabled={disabled}
        aria-expanded={expanded}
        aria-controls={expanded ? listId : undefined}
        aria-autocomplete="list"
        aria-activedescendant={
          expanded && matches[active] ? optionId(active) : undefined
        }
        onFocus={() => setOpen(true)}
        onClick={() => setOpen(true)}
        onBlur={() => {
          setOpen(false);
          setActive(-1);
        }}
        onChange={(event) => {
          onChange(event.target.value);
          setOpen(true);
          setActive(-1);
        }}
        onKeyDown={(event) => {
          if (event.key === "Escape" && expanded) {
            event.stopPropagation();
            setOpen(false);
            setActive(-1);
          } else if (event.key === "Enter" && expanded && matches[active]) {
            event.preventDefault();
            choose(matches[active]);
          } else if (
            (event.key === "ArrowDown" || event.key === "ArrowUp") &&
            matches.length
          ) {
            event.preventDefault();
            const next =
              event.key === "ArrowDown"
                ? (active + 1) % matches.length
                : (Math.max(active, 0) + matches.length - 1) % matches.length;
            setOpen(true);
            setActive(next);
            requestAnimationFrame(() =>
              document
                .getElementById(optionId(next))
                ?.scrollIntoView({ block: "nearest" }),
            );
          }
        }}
      />
      {expanded && (
        <div
          className="combobox-list"
          id={listId}
          role="listbox"
          aria-label={input.placeholder}
        >
          {matches.map((option, index) => (
            <button
              key={option}
              id={optionId(index)}
              type="button"
              role="option"
              className="combobox-option"
              data-active={index === active}
              aria-selected={index === active}
              tabIndex={-1}
              onMouseDown={(event) => event.preventDefault()}
              onClick={() => choose(option)}
            >
              {option}
            </button>
          ))}
        </div>
      )}
    </div>
  );
}
