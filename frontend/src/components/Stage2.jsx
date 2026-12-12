import { useState } from 'react';
import Markdown from './Markdown';
import { describeEntry, resolveMember, entryStatus } from '../council';
import StatusDot from './StatusDot';
import TabBar from './TabBar';
import { useTabIds } from '../useTabIds';
import CostBadge from './CostBadge';
import { costTitle, forMember, forStage, useCurrency } from '../costs';
import './Stage2.css';

// Replace "Response X" with the member label (bold). Needs label_to_member.
function deAnonymizeText(text, labelToMember, council) {
  if (!labelToMember) return text;
  return text.replace(/Response ([A-Z])\b/g, (match, letter) => {
    const member = resolveMember(council, labelToMember[letter]);
    return member ? `**${member.label}**` : match;
  });
}

export default function Stage2({
  rankings,
  council,
  labelToMember,
  aggregateRankings,
  usage,
  skipped = false,
  showTitle = true,
}) {
  const [activeTab, setActiveTab] = useState(null); // selected member_id
  const ids = useTabIds();
  const { currency, rate } = useCurrency();

  if (skipped) {
    return (
      <div className="stage stage2">
        {showTitle && <h3 className="stage-title">Stage 2: Peer Rankings</h3>}
        <div className="entry-note">Stage 2 skipped - fewer than 2 answers</div>
      </div>
    );
  }

  if (!rankings || rankings.length === 0) {
    return null;
  }

  const items = rankings.map((r) => describeEntry(r, council));
  const found = rankings.findIndex((r, i) => (r.member_id ?? i) === activeTab);
  const index = found >= 0 ? found : 0;
  const active = items[index];
  const parsed = rankings[index].parsed_ranking;
  const status = entryStatus(rankings[index]);
  const unparsed =
    status === 'done' && !!active.content && Array.isArray(parsed) && parsed.length === 0;

  const letterLabel = (letter) =>
    resolveMember(council, labelToMember?.[letter])?.label || letter;

  return (
    <div className="stage stage2">
      {showTitle && (
        <h3 className="stage-title">
          Stage 2: Peer Rankings
          <CostBadge records={forStage(usage, 2)} />
        </h3>
      )}

      <h4>Raw Evaluations</h4>
      <p className="stage-description">
        Each model evaluated all responses (anonymized as Response A, B, C, etc.) and provided rankings.
        Below, model names are shown in <strong>bold</strong> for readability, but the original evaluation used anonymous labels.
      </p>

      <TabBar
        label="Stage 2 evaluations"
        ids={ids}
        activeIndex={index}
        onSelect={(i) => setActiveTab(rankings[i].member_id ?? i)}
        tabs={items.map((item, i) => ({
          key: rankings[i].member_id ?? i,
          title: costTitle(forMember(usage, 2, rankings[i].member_id), currency, rate),
          content: (
            <>
              <StatusDot status={entryStatus(rankings[i])} />
              {item.label}
            </>
          ),
        }))}
      />

      <div className="tab-content" role="tabpanel" id={ids.panelId} aria-labelledby={ids.tabId(index)}>
        <div className="ranking-model">{active.model}</div>
        {active.content && (
          <div className="ranking-content markdown-content">
            <Markdown>
              {deAnonymizeText(active.content, labelToMember, council)}
            </Markdown>
          </div>
        )}
        {!active.content && !active.error && (
          <div className="entry-note">
            {status === 'waiting' ? 'Waiting...' : status === 'writing' ? 'Writing...' : ''}
          </div>
        )}
        {active.error && (
          <div className={`entry-note ${status === 'error' ? 'is-error' : ''}`}>
            {status === 'cancelled' ? 'Cancelled' : `Error: ${active.error}`}
          </div>
        )}
        {unparsed && (
          <div className="entry-note is-error">
            Ranking could not be parsed - excluded from the average
          </div>
        )}

        {parsed && parsed.length > 0 && (
          <div className="parsed-ranking">
            <strong>Extracted Ranking:</strong>
            <ol>
              {parsed.map((letter, i) => (
                <li key={i}>{letterLabel(letter)}</li>
              ))}
            </ol>
          </div>
        )}
      </div>

      {aggregateRankings && aggregateRankings.length > 0 && (
        <div className="aggregate-rankings">
          <h4>Aggregate Rankings (Street Cred)</h4>
          <p className="stage-description">
            Combined results across all peer evaluations (lower score is better):
          </p>
          <div className="aggregate-list">
            {aggregateRankings.map((agg, i) => (
              <div key={i} className="aggregate-item">
                <span className="rank-position">#{i + 1}</span>
                <span className="rank-model">
                  {resolveMember(council, agg.member_id)?.label || agg.member_id}
                </span>
                <span className="rank-score">
                  Avg: {agg.avg_position.toFixed(2)}
                </span>
                <span className="rank-count">({agg.votes} votes)</span>
              </div>
            ))}
          </div>
        </div>
      )}
    </div>
  );
}
