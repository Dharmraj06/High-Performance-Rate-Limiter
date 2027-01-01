import { Link } from 'react-router-dom'
import Section from '../components/Section.jsx'
import { SectionLabel, PageHeading, SectionHeading, BodyText, Mono } from '../components/Typography.jsx'
import { RiskGateDiagram } from '../components/ArchDiagram.jsx'

const REPO = 'https://github.com/Dharmraj06/RiskGate'
const DOCS = `${REPO}/blob/main/docs/riskgate`

const FOCUS = 'focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-white focus-visible:ring-offset-2 focus-visible:ring-offset-black'

/* One run of `make demo` on 31 December 2026: the first 45 seconds. */
const DEMO_RUN = [
  { client: 'Shopper',             kind: 'Normal',   tier: 'NORMAL',   outcome: 'All 15 requests served' },
  { client: 'Partner sync',        kind: 'Normal',   tier: 'NORMAL',   outcome: 'All 104 requests served' },
  { client: 'Order enumeration',   kind: 'Attacker', tier: 'RESTRICT', outcome: 'Slowed to 0.13 requests/s' },
  { client: 'Credential stuffing', kind: 'Attacker', tier: 'RESTRICT', outcome: 'Slowed to 0.07 requests/s' },
]

const TIERS = [
  { tier: 'NORMAL',   burst: '20', rate: '3',    when: 'Default' },
  { tier: 'THROTTLE', burst: '5',  rate: '0.75', when: 'Suspicious score, confirmed' },
  { tier: 'RESTRICT', burst: '2',  rate: '0.1',  when: 'Still suspicious, confirmed again' },
]

/* docs/riskgate/RESULTS.md and PERFORMANCE.md. Keep the verdicts as they are there. */
const RESULTS = [
  {
    verdict: 'No',
    question: 'Does ML spot unseen kinds of abuse better than simple rules?',
    detail: 'It caught 57.5% of the abusive clients, tuned rules 56.0%. We found later that one obvious rule more would have caught 95%, so for unknown attacks we recommend rules.',
  },
  {
    verdict: 'No',
    question: 'Does it reduce abuse at almost no cost to normal clients?',
    detail: '80% less abuse got through than with conventional limits. But 0.66 percentage points more legitimate requests were refused, and the pass mark was 0.5.',
  },
  {
    verdict: 'Yes',
    question: 'Is the added delay small?',
    detail: 'About 0.02 ms for the median request and at most 1.4 ms at p99 more than conventional limits, at half load on shared GitHub machines. Compared with no gateway, up to 0.17 ms and 1.8 ms.',
  },
]

const FAILURES = [
  ['The Python service stops', 'Tiers expire within 60 seconds. The conventional limits stay.'],
  ['Redis stops or hangs', 'The gateway limits from memory and returns to Redis by itself.'],
  ['The API stops', 'Clients get a clear error. Limits still apply.'],
]

const LIMITS = [
  'All traffic was generated, and one author wrote both the attacks and the normal clients.',
  'It slowed down every client of a legitimate app with many dead links.',
  'The model did not notice coupon guessing at all. Better rules would have.',
  'A client that was slowed down stays so for about 10 minutes after it starts to behave well.',
  'A few computers with slow connections can still block the gateway, so public use needs a proxy in front.',
  'If abuse is rare, most alarms are false: with 1% abusive clients, about two of three slowed clients would be legitimate.',
]

function TableHead({ columns }) {
  return (
    <thead>
      <tr style={{ borderBottom: '1px solid var(--border-strong)', backgroundColor: 'var(--bg-subtle)' }}>
        {columns.map(({ label, right }) => (
          <th
            key={label}
            scope="col"
            className={`px-4 py-3 text-xs font-medium sm:px-6 ${right ? 'text-right' : 'text-left'}`}
            style={{ color: 'var(--text-secondary)' }}
          >
            {label}
          </th>
        ))}
      </tr>
    </thead>
  )
}

function Cell({ children, right, mono, primary }) {
  return (
    <td
      className={`px-4 py-3 text-sm sm:px-6 ${right ? 'text-right tabular-nums' : 'text-left'}`}
      style={{
        color: primary ? 'var(--text-primary)' : 'var(--text-secondary)',
        fontFamily: mono ? 'var(--font-mono)' : 'inherit',
      }}
    >
      {children}
    </td>
  )
}

function ExternalLink({ href, children, solid = false }) {
  return (
    <a
      href={href}
      target="_blank"
      rel="noopener noreferrer"
      className={`inline-flex items-center justify-center rounded px-5 py-2.5 text-sm font-medium no-underline transition-opacity hover:opacity-85 ${FOCUS}`}
      style={solid
        ? { color: '#000000', backgroundColor: '#ffffff', border: '1px solid #ffffff' }
        : { color: 'var(--text-primary)', border: '1px solid var(--border-strong)' }}
    >
      {children}
    </a>
  )
}

export default function RiskGate() {
  return (
    <main>

      {/* ── Hero ────────────────────────────────────────────────────── */}
      <Section id="hero">
        <div className="page-container grid gap-10 lg:grid-cols-2 lg:items-center">
          <div className="min-w-0">
            <PageHeading className="mb-4">RiskGate</PageHeading>
            <p className="text-lg leading-relaxed" style={{ color: 'var(--text-primary)' }}>
              Slows down the clients that behave like attackers, even when they stay below the rate limit.
            </p>
            <BodyText className="mt-4">
              A C++ gateway limits every client in front of an API. In the background, a Python service scores
              how each client behaves and tightens the limit of suspicious ones, step by step. Nobody is banned.
            </BodyText>
            <div className="mt-7 flex flex-wrap gap-3">
              <ExternalLink href={REPO} solid>View on GitHub</ExternalLink>
              <ExternalLink href={`${DOCS}/DEMO.md`}>Demo guide</ExternalLink>
            </div>
          </div>

          <div className="surface-card surface-card-strong min-w-0 overflow-x-auto">
            <table className="w-full border-collapse">
              <caption className="px-4 py-4 text-left text-sm sm:px-6" style={{ color: 'var(--text-secondary)' }}>
                One demo run after 45 seconds. All four clients stay below the conventional limit of 3 requests per second.
              </caption>
              <TableHead columns={[{ label: 'Client' }, { label: 'Tier' }, { label: 'Outcome' }]} />
              <tbody>
                {DEMO_RUN.map(({ client, kind, tier, outcome }) => (
                  <tr key={client} style={{ borderTop: '1px solid var(--border)', backgroundColor: kind === 'Attacker' ? 'var(--bg-subtle)' : 'transparent' }}>
                    <Cell primary>
                      {client}
                      <span className="block text-xs" style={{ color: 'var(--text-secondary)' }}>{kind}</span>
                    </Cell>
                    <Cell mono primary={kind === 'Attacker'}>{tier}</Cell>
                    <Cell>{outcome}</Cell>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      </Section>

      {/* ── How it works ────────────────────────────────────────────── */}
      <Section id="how-it-works" border>
        <div className="page-container">
          <SectionHeading className="mb-2">Scoring happens beside the request, not in its way</SectionHeading>
          <div className="prose-narrow">
            <BodyText className="mb-8">
              The model looks at speed, regularity, the variety of pages, and the share of failed logins and missing
              pages. It never sees the address, the browser or the time of day.
            </BodyText>
          </div>
          <div className="surface-card" style={{ padding: '32px 20px' }}>
            <RiskGateDiagram />
          </div>

          <div className="surface-card mt-6 overflow-x-auto">
            <table className="w-full border-collapse">
              <TableHead columns={[{ label: 'Tier' }, { label: 'Burst', right: true }, { label: 'Requests/s', right: true }, { label: 'When' }]} />
              <tbody>
                {TIERS.map(({ tier, burst, rate, when }) => (
                  <tr key={tier} style={{ borderTop: '1px solid var(--border)' }}>
                    <Cell mono primary>{tier}</Cell>
                    <Cell right mono>{burst}</Cell>
                    <Cell right mono>{rate}</Cell>
                    <Cell>{when}</Cell>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      </Section>

      {/* ── Results ─────────────────────────────────────────────────── */}
      <Section id="results" border>
        <div className="page-container">
          <SectionHeading className="mb-2">Two of three goals were missed</SectionHeading>
          <div className="prose-narrow">
            <BodyText className="mb-8">
              The questions and pass marks were published before any test traffic was recorded.
            </BodyText>
          </div>
          <div className="grid gap-6 md:grid-cols-3">
            {RESULTS.map(({ verdict, question, detail }) => (
              <div key={question} className="surface-card card-pad-lg flex h-full flex-col">
                <span className="text-3xl font-semibold" style={{ color: 'var(--text-primary)', letterSpacing: '-0.03em' }}>{verdict}</span>
                <h3 className="mt-3 text-sm font-medium leading-relaxed" style={{ color: 'var(--text-primary)' }}>{question}</h3>
                <p className="mt-3 text-sm leading-relaxed" style={{ color: 'var(--text-secondary)' }}>{detail}</p>
              </div>
            ))}
          </div>

          <div className="mt-10 grid gap-x-12 gap-y-10 md:grid-cols-2">
            <div className="min-w-0">
              <h3 className="mb-4 text-base font-semibold" style={{ color: 'var(--text-primary)' }}>Limits to know</h3>
              <ul className="list-disc space-y-2 pl-5 text-sm leading-relaxed" style={{ color: 'var(--text-secondary)' }}>
                {LIMITS.map(text => <li key={text}>{text}</li>)}
              </ul>
            </div>
            <div className="min-w-0">
              <h3 className="mb-4 text-base font-semibold" style={{ color: 'var(--text-primary)' }}>When a part fails</h3>
              <dl className="space-y-3 text-sm leading-relaxed">
                {FAILURES.map(([failure, effect]) => (
                  <div key={failure}>
                    <dt style={{ color: 'var(--text-primary)' }}>{failure}</dt>
                    <dd style={{ color: 'var(--text-secondary)' }}>{effect}</dd>
                  </div>
                ))}
              </dl>
            </div>
          </div>

          <div className="mt-8 flex flex-wrap gap-3">
            <ExternalLink href={`${DOCS}/RESULTS.md`}>Full results</ExternalLink>
            <ExternalLink href={`${DOCS}/PERFORMANCE.md`}>Performance</ExternalLink>
            <ExternalLink href={`${DOCS}/LIMITATIONS.md`}>All limitations</ExternalLink>
          </div>
        </div>
      </Section>

      {/* ── Try it ──────────────────────────────────────────────────── */}
      <Section id="try-it" border>
        <div className="page-container">
          <SectionHeading className="mb-2">Try it</SectionHeading>
          <div className="prose-narrow">
            <BodyText className="mb-6">
              In a copy of the repository, with Docker. The first build takes several minutes; <Mono>traffic</Mono> then
              sends two normal clients and two attackers.
            </BodyText>
          </div>
          <pre
            className="surface-card card-pad-md overflow-x-auto text-sm leading-loose"
            style={{ fontFamily: 'var(--font-mono)', color: 'var(--text-primary)' }}
          >
            <code>{'docker compose up --build --wait\ndocker compose run --rm traffic\ndocker compose down'}</code>
          </pre>
        </div>
      </Section>

      {/* ── The library underneath ──────────────────────────────────── */}
      <Section id="rate-limiter" border>
        <div className="page-container">
          <div className="surface-card surface-card-strong card-pad-lg flex flex-col gap-6 md:flex-row md:items-center md:justify-between">
            <div className="min-w-0">
              <SectionLabel>Where it started</SectionLabel>
              <h3 className="mb-3 text-xl font-semibold" style={{ color: 'var(--text-primary)' }}>
                The C++ rate limiter underneath
              </h3>
              <p className="text-sm leading-relaxed" style={{ color: 'var(--text-secondary)', maxWidth: '36rem' }}>
                Four in-memory algorithms with 64 shards and a Redis token bucket, with diagrams and benchmarks.
              </p>
            </div>
            <Link
              to="/rate-limiter"
              className={`inline-flex shrink-0 items-center justify-center gap-2 rounded px-6 py-2.5 text-sm font-medium no-underline transition-opacity hover:opacity-90 ${FOCUS}`}
              style={{ color: '#000000', backgroundColor: '#ffffff', border: '1px solid #ffffff' }}
            >
              See the library <span aria-hidden="true">&rarr;</span>
            </Link>
          </div>
        </div>
      </Section>

    </main>
  )
}
