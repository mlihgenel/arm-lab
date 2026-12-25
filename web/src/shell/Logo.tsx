import { useDark } from "../state/theme";
import { text } from "../text/en";
import dark from "./logo/arm-dark.webp";
import light from "./logo/arm-light.webp";
import css from "./Logo.module.css";

// The word in the letters of the logo (Anton), as a shape: no page loads that font for six letters.
const WORD = "M1.7 100 11.4 0H45.3L54.8 100H35.9L34.4 83.9H22.4L21.1 100ZM23.8 67.9H32.9L28.5 17H27.6ZM65.6 100V0H96.2Q103.9 0 107.8 3.5Q111.8 7 113.1 13.3Q114.4 19.5 114.4 28Q114.4 36.2 112.4 41.1Q110.3 46 104.5 47.8Q109.3 48.8 111.2 52.5Q113.1 56.2 113.1 62.2V100H93.3V60.9Q93.3 56.5 91.6 55.4Q89.8 54.4 85.8 54.4V100ZM85.9 37H90.7Q94.9 37 94.9 28Q94.9 22.2 94 20.3Q93.1 18.5 90.6 18.5H85.9ZM125.7 100V0H156.1L164.5 61L172.9 0H203.6V100H185.3V28L173.9 100H155.9L143.7 28V100ZM217.1 100V0H237.1V83H257.7V100ZM265.3 100 275 0H308.9L318.4 100H299.5L298.1 83.9H286L284.8 100ZM287.4 67.9H296.5L292.1 17H291.2ZM329.2 100V0H356.3Q367.2 0 372.2 5.3Q377.1 10.6 377.1 22.8V27.2Q377.1 34.3 374.6 38.6Q372.1 43 366.9 44.4Q373.7 46.1 376 52.4Q378.3 58.6 378.3 67.7Q378.3 77.4 376.5 84.7Q374.6 91.9 369.9 96Q365.1 100 356.3 100ZM348.7 37.7H352.8Q355.6 37.7 356.4 35.5Q357.2 33.4 357.2 30.3V20.3Q357.2 15.5 352.9 15.5H348.7ZM350.7 82.4Q358.5 82.4 358.5 75V62.5Q358.5 58.2 357.2 55.8Q355.9 53.3 352.4 53.3H348.7V82.3Q350 82.4 350.7 82.4Z";

/** The arm stands on the word. The pictures differ only in their outline. */
export function Logo() {
  return (
    <span role="img" aria-label={text.title} className={css.logo}>
      <img src={useDark() ? dark : light} alt="" width="74" height="58" draggable={false} />
      <svg viewBox="0 0 380 100" aria-hidden><path d={WORD} fill="currentColor" /></svg>
    </span>
  );
}
