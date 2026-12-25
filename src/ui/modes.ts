import type { OverlayMode } from "../core/protocol";
import type { KeyLabels } from "../core/shortcuts";

export interface ModeInfo {
  mode: OverlayMode;
  label: string;
  /** What the mode does, on its button and on Run. */
  hint: string;
  /** More on it, on its button alone. */
  more?: string;
  /** What the main button says. */
  run: string;
  key: keyof KeyLabels;
}

const INFO: Record<OverlayMode, Omit<ModeInfo, "mode">> = {
  act: { label: "Act", hint: "It clicks and types for you, with the app in front.", run: "Run", key: "modeAct" },
  background: { label: "Background", hint: "It clicks and types for you, without bringing the app to the front.", more: "Your mouse and keyboard pause it only during a step that takes them over.", run: "Run", key: "modeBackground" },
  dry: { label: "Dry run", hint: "It plans every step and shows them, but touches nothing.", run: "Plan", key: "modeDry" },
  guide: { label: "Guide", hint: "It points at where to click, and you do the clicking.", run: "Guide me", key: "modeGuide" },
};

const ZH: Record<OverlayMode, Pick<ModeInfo, "label" | "hint" | "run" | "more">> = {
  act: { label: "前台执行", hint: "将应用切到前台，自动点击和输入。", run: "执行" },
  background: { label: "后台执行", hint: "在后台操作应用，无需切换到前台。", more: "仅当某一步接管键鼠时，使用键鼠才会暂停任务。", run: "执行" },
  dry: { label: "预演", hint: "只列出操作步骤，不实际操作电脑。", run: "生成计划" },
  guide: { label: "引导", hint: "标出点击位置，由你亲自操作。", run: "开始引导" },
};

export const RU: Record<OverlayMode, Pick<ModeInfo, "label" | "hint" | "run" | "more">> = {
  act: { label: "Действие", hint: "Нажимает кнопки и печатает за вас, приложение на переднем плане.", run: "Запустить" },
  background: { label: "Фон", hint: "Нажимает и печатает за вас, не выводя приложение вперёд.", more: "Мышь и клавиатура ставят его на паузу только во время шага, который их перехватывает.", run: "Запустить" },
  dry: { label: "Пробный", hint: "Расписывает каждый шаг и показывает их, ничего не трогая.", run: "План" },
  guide: { label: "Подсказка", hint: "Показывает, куда нажать, а нажимаете вы сами.", run: "Вести меня" },
};

export const modeInfo = (mode: OverlayMode, zh = false, ru = false): ModeInfo => ({
  mode, ...INFO[mode], ...(zh ? ZH[mode] : ru ? RU[mode] : {}),
});

/** In this order; their keys, Cmd/Ctrl+1 to 4, follow it. */
export const MODES: readonly ModeInfo[] = (["act", "background", "dry", "guide"] as const).map((mode) => modeInfo(mode));
