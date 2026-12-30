import type { DialogueNode, Instance, Manifest } from "./manifest";
import { objective, type Progress } from "./quests";

/** An open conversation: the entity, the dialogue line showing (null when it has no dialogue), and quest news. */
export interface Talk {
  entity: Instance;
  node: DialogueNode | null;
  notes: string[];
}

/** The dialogue an entity speaks: the one it names, or else one written for it. */
/** The conversation box: the current line, quest news, and numbered replies (number keys or click). */
export function DialogueBox({ talk, onChoose }: { talk: Talk; onChoose: (n: number) => void }) {
  const { entity, node, notes } = talk;
  const replies = node?.choices.length ? node.choices.map((c) => c.text) : ["Leave"];
  return (
    <div className="talk">
      {node ? (
        <p>
          <b>{node.speaker || entity.name}:</b> {node.text}
        </p>
      ) : (
        !notes.length && <p>{entity.name} has nothing to say right now.</p>
      )}
      {notes.map((n) => (
        <p key={n} className="note">
          {n}
        </p>
      ))}
      <ol>
        {replies.map((r, i) => (
          <li key={i} onClick={() => onChoose(i)}>
            {r}
          </li>
        ))}
      </ol>
    </div>
  );
}

/** HUD lines for the quests under way. */
export function QuestTracker({ m, progress }: { m: Manifest; progress: Progress }) {
  const going = (m.quests ?? []).filter((q) => progress[q.id] && progress[q.id] !== "done");
  return going.map((q) => (
    <div key={q.id} className="quest">
      {q.title}: {objective(m, q, progress)}
    </div>
  ));
}

/** Every quest and where the player stands on it, toggled with J. */
export function QuestLog({ m, progress, onReset }: { m: Manifest; progress: Progress; onReset: () => void }) {
  const giver = (id: string) => m.instances.find((i) => i.id === id)?.name ?? id;
  return (
    <div className="log">
      <h3>Quests</h3>
      {(m.quests ?? []).map((q) => (
        <div key={q.id}>
          <b>{q.title}</b> · {progress[q.id] ? objective(m, q, progress) : `not started: talk to ${giver(q.giver)}`}
          <div>{q.description}</div>
        </div>
      ))}
      {!m.quests?.length && <div>This world has no quests yet.</div>}
      {m.quest_problems?.map((p) => (
        <div key={p} className="note">
          {p}
        </div>
      ))}
      <button onClick={onReset}>Start quests over</button>
      <div>J closes the quest log</div>
    </div>
  );
}
