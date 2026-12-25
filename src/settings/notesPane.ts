import { el } from "../ui/dom";
import type { AppNotes, NotesApi } from "./api";

const ABOUT =
  "Short notes the agent follows in one app, such as Mail: Sign emails with 'Best, Sam'. " +
  "A note goes to the model provider only with a request for that app: one that names the app, " +
  "or one you send while you are in it. Up to 10 apps, 5 notes each, 200 characters a note. " +
  "The check before risky steps never reads notes.";

/** The Settings pane that adds and removes notes for one app, and turns sending them off. */
const ABOUT_RU =
  "Короткие заметки, которых агент придерживается в одном приложении, например «Почта»: подписывать письма «С уважением, Сам». " +
  "Заметка уходит провайдеру модели только с запросом к этому приложению: тем, где названо приложение, " +
  "или тем, что вы отправляете, находясь в нём. До 10 приложений, по 5 заметок, до 200 символов. " +
  "Проверка рискованных шагов заметки не читает.";

export async function notesPane(into: HTMLElement, api: NotesApi, zh = false, ru = false): Promise<void> {
  const list = el("ul", { "data-part": "app-notes", class: "history" });
  const never = el("input", { type: "checkbox" });
  const app = el("input", { type: "text" });
  const note = el("input", { type: "text" });
  const add = el("button", { type: "button", class: "btn primary" }, [zh ? "添加备注" : ru ? "Добавить заметку" : "Add note"]);

  let shown: AppNotes | null = null;

  /** Shows the notes a change returns; on refusal, the reason and the notes as they were before it. */
  const apply = async (change: Promise<AppNotes>): Promise<boolean> => {
    into.querySelector("[role=alert]")?.remove();
    try {
      fill(await change);
      return true;
    } catch (error) {
      if (shown !== null) fill(shown);
      const reason = el("p", { role: "alert", class: "alert" }, [error instanceof Error ? error.message : String(error)]);
      into.append(reason);
      reason.scrollIntoView({ block: "nearest" });
      return false;
    }
  };

  const fill = (notes: AppNotes): void => {
    shown = notes;
    never.checked = notes.neverSend;
    if (notes.apps.length === 0) return void list.replaceChildren(el("li", { class: "empty" }, [zh ? "暂无备注。" : ru ? "Заметок пока нет." : "No notes yet."]));
    list.replaceChildren(
      ...notes.apps.map(({ app: name, notes: texts }) =>
        el("li", {}, [
          el("span", { class: "request" }, [name]),
          ...texts.map((text, index) => {
            const remove = el("button", { type: "button", class: "btn link", "aria-label": `Remove "${text}" from ${name}` }, [zh ? "删除" : ru ? "Удалить" : "Remove"]);
            remove.addEventListener("click", () => void apply(api.removeAppNote(name, index)));
            return el("span", { class: "summary" }, [text, " ", remove]);
          }),
        ]),
      ),
    );
  };

  never.addEventListener("change", () => void apply(api.setNeverSendNotes(never.checked)));
  add.addEventListener("click", async () => {
    if (await apply(api.addAppNote(app.value, note.value))) note.value = "";
  });

  const label = (text: string, control: HTMLElement, hint: string): HTMLElement =>
    el("label", { class: "field-row", "data-draft": control === app ? "App" : control === note ? "Note" : "Never send notes" }, [el("span", { class: "label" }, [text]), control, el("span", { class: "hint" }, [hint])]);

  into.append(
    el("p", { class: "hint" }, [zh ? "为特定应用添加操作偏好。仅在请求提及该应用或你正在使用该应用时，才将备注发给模型。最多 10 个应用，每个应用 5 条，每条 200 字。风险检查不会读取备注。" : ru ? ABOUT_RU : ABOUT]),
    list,
    label(zh ? "应用" : ru ? "Приложение" : "App", app, zh ? "填写应用显示的名称，例如“邮件”。" : ru ? "Как оно отображается, например «Почта»." : "As its name appears, for example Mail."),
    label(zh ? "备注" : ru ? "Заметка" : "Note", note, zh ? "一条简短指令，最多 200 字。" : ru ? "Одна короткая инструкция, до 200 символов." : "One short instruction, up to 200 characters."),
    add,
    label(zh ? "不发送备注" : ru ? "Не отправлять заметки" : "Never send notes", never, zh ? "备注仅保存在本机，不随请求发送。" : ru ? "Заметки хранятся только здесь и никуда не отправляются." : "Your notes stay here, and none goes with any request."),
  );
  // Every change reads the file first, so none can succeed while it cannot be read.
  const readable = await apply(api.appNotes());
  never.disabled = add.disabled = !readable;
}
