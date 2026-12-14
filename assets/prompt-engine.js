// ── UNIFIED PROMPT ENGINE CONSOLE LOGIC ──
var wizCurrentStep = 1;
var selectedPromptType = 'recovery'; // recovery, system, new_thread, snippet
var selectedSnippetNum = 1;
var selectedPlatform = 'SeedReflections Workspace';
var selectedLength = 'short';

function selectPromptType(type) {
  selectedPromptType = type;

  // Highlight card
  document.querySelectorAll('.wiz-card').forEach(function(c){
    c.classList.toggle('active', c.id === 'card-type-' + type);
    c.setAttribute('aria-pressed', c.classList.contains('active') ? 'true' : 'false');
  });

  // Show snippets subgrid if snippet mode is selected
  var subgrid = document.getElementById('snippets-subgrid');
  subgrid.style.display = (type === 'snippet') ? 'grid' : 'none';

  // Update footer button name
  var nextBtn = document.getElementById('btn-wiz-next');
  if (type === 'snippet') {
    nextBtn.textContent = 'Next: Choose Snippet';
  } else {
    nextBtn.textContent = 'Next: Platform Details';
  }
}

function selectSnippetCard(num) {
  selectedSnippetNum = num;
  document.querySelectorAll('.snippet-select-card').forEach(function(c){
    c.classList.toggle('active', c.id === 'scard-snip-' + num);
    c.setAttribute('aria-pressed', c.classList.contains('active') ? 'true' : 'false');
  });
}

function selectPlatformVal(plat) {
  selectedPlatform = plat;
}

function selectLengthVal(len) {
  selectedLength = len;
  var note = document.getElementById('wchunking-note');
  note.style.display = (len === 'long' || len === 'xlarge') ? 'flex' : 'none';
}

function switchWizPanel(step) {
  document.querySelectorAll('.wiz-step').forEach(function(p){ p.classList.remove('active'); });
  document.getElementById('wiz-step-' + step).classList.add('active');

  // Update indicators
  document.getElementById('wiz-step-indicator').textContent = 'Step ' + step + ' of 4';
  document.getElementById('wiz-progress-fill').style.width = (step * 25) + '%';

  // Update buttons
  var prevBtn = document.getElementById('btn-wiz-prev');
  var nextBtn = document.getElementById('btn-wiz-next');

  prevBtn.style.visibility = (step === 1) ? 'hidden' : 'visible';

  if (step === 4) {
    nextBtn.textContent = 'Reset Engine';
  } else if (step === 3) {
    nextBtn.textContent = 'Generate Custom Prompt';
  } else if (step === 1) {
    nextBtn.textContent = (selectedPromptType === 'snippet') ? 'Next: Choose Snippet' : 'Next: Platform Details';
  } else {
    nextBtn.textContent = (selectedPromptType === 'system') ? 'Generate Instructions' : 'Next: Setup Focus';
  }
}

function nextWizStep() {
  if (wizCurrentStep === 4) {
    // Reset wizard
    wizCurrentStep = 1;
    switchWizPanel(1);
    return;
  }

  // Routing skips logic based on mode
  if (wizCurrentStep === 1) {
    // If Pre-made snippet, skip step 2 & 3 and go straight to step 4 (pre-made)
    if (selectedPromptType === 'snippet') {
      wizCurrentStep = 4;
      compileWizardPrompt();
      switchWizPanel(4);
      return;
    }

    // Hide length options if not in recovery mode
    document.getElementById('wiz-length-block').style.display = (selectedPromptType === 'recovery') ? 'block' : 'none';

    wizCurrentStep = 2;
    switchWizPanel(2);
  } else if (wizCurrentStep === 2) {
    // If System Prompt, skip step 3 and go straight to step 4
    if (selectedPromptType === 'system') {
      wizCurrentStep = 4;
      compileWizardPrompt();
      switchWizPanel(4);
      return;
    }

    // Hide focus checklist if new thread starter
    document.getElementById('wiz-focus-block').style.display = (selectedPromptType === 'new_thread') ? 'none' : 'block';

    wizCurrentStep = 3;
    switchWizPanel(3);
  } else if (wizCurrentStep === 3) {
    wizCurrentStep = 4;
    compileWizardPrompt();
    switchWizPanel(4);
  }
}

function prevWizStep() {
  if (wizCurrentStep === 4) {
    if (selectedPromptType === 'snippet') {
      wizCurrentStep = 1;
      switchWizPanel(1);
      return;
    }
    if (selectedPromptType === 'system') {
      wizCurrentStep = 2;
      switchWizPanel(2);
      return;
    }
    wizCurrentStep = 3;
    switchWizPanel(3);
  } else if (wizCurrentStep === 3) {
    wizCurrentStep = 2;
    switchWizPanel(2);
  } else if (wizCurrentStep === 2) {
    wizCurrentStep = 1;
    switchWizPanel(1);
  }
}

function compileWizardPrompt() {
  var outputEl = document.getElementById('wiz-console-output');
  var sigEl = document.getElementById('wiz-console-title');
  var guideEl = document.getElementById('wiz-usage-guidelines');

  if (selectedPromptType === 'snippet') {
    var snip = PREMADE_SNIPPETS[selectedSnippetNum.toString()];
    var text = snip ? snip.text.replace(/\\n/g, '\n') : '';

    sigEl.textContent = 'SCIA v4.0 Pre-made Snippet';
    outputEl.textContent = text + '\n\n---SIGNATURE---\nType: Seed Reflections-PREMADE-SNIPPET-' + selectedSnippetNum + '\nProtocol: Seed Reflections (SCIA v4.0)\n---END SIGNATURE---';

    guideEl.innerHTML = `
      <li>Click <strong>Open in Workspace →</strong> to load this prompt into your Workspace composer, attach specific <code>@</code>-sources or a Project scope, and press Send when ready.</li>
      <li>Or copy it and paste it into ChatGPT, Claude, or Gemini—then import the result back into SeedReflections.</li>
    `;
    syncWorkspaceRunButton();
    return;
  }

  if (selectedPromptType === 'system') {
    // Generate permanent custom system instructions
    var platKey = selectedPlatform.toLowerCase();
    if (platKey.indexOf('workspace') >= 0 || platKey.indexOf('seedreflections') >= 0) platKey = 'workspace';
    else if (platKey.indexOf('chatgpt') >= 0) platKey = 'chatgpt';
    else if (platKey.indexOf('claude') >= 0) platKey = 'claude';
    else if (platKey.indexOf('gemini') >= 0) platKey = 'gemini';
    else platKey = 'universal';

    var sysText = SYSTEM_INSTRUCTION_TEMPLATES[platKey] || SYSTEM_INSTRUCTION_TEMPLATES.universal;
    var sysGuideText = SYSTEM_GUIDE_TEXTS[platKey] || SYSTEM_GUIDE_TEXTS.universal;

    sigEl.textContent = 'SeedReflections Evidence Instructions (' + selectedPlatform + ')';
    outputEl.textContent = sysText;

    guideEl.innerHTML = `
      <li>Copy the instructions block above.</li>
      <li>${sysGuideText}</li>
      <li>Future responses will separate confirmed decisions from proposed inferences and flag missing evidence instead of guessing.</li>
    `;
    syncWorkspaceRunButton();
    return;
  }

  if (selectedPromptType === 'new_thread') {
    // Generate thread starter
    var intent = document.getElementById('wiz-intent').value.trim();
    var starter = buildNewThreadPrompt(intent, selectedPlatform);

    sigEl.textContent = 'SeedReflections Thread Starter (' + selectedPlatform + ')';
    outputEl.textContent = starter;

    guideEl.innerHTML = `
      <li>Click <strong>Open in Workspace →</strong> to load this starter into your Workspace composer so you can choose sources and send, or copy it into an external chat.</li>
      <li>State your source scope explicitly so findings remain traceable to exact passages.</li>
    `;
    syncWorkspaceRunButton();
    return;
  }

  if (selectedPromptType === 'recovery') {
    // Recovery prompt builder
    var intent = document.getElementById('wiz-intent').value.trim();

    // Focus areas
    const focuses = [];
    if (document.getElementById('wfocus-stuck').checked)     focuses.push('stuck');
    if (document.getElementById('wfocus-code').checked)      focuses.push('code');
    if (document.getElementById('wfocus-ideas').checked)     focuses.push('ideas');
    if (document.getElementById('wfocus-next').checked)      focuses.push('next');
    if (document.getElementById('wfocus-drift').checked)     focuses.push('drift');
    if (document.getElementById('wfocus-decisions').checked) focuses.push('decisions');

    var recPrompt = buildPrompt(intent, selectedPlatform, selectedLength, focuses);
    var recSig = buildSignature(selectedPlatform, selectedLength, focuses);

    sigEl.textContent = 'SeedReflections Recovery Action (' + selectedPlatform + ')';
    outputEl.textContent = recPrompt + '\n\n---GENERATOR-SIGNATURE---\n' + recSig + '\n---END---';

    guideEl.innerHTML = `
      <li>Click <strong>Open in Workspace →</strong> to load this prompt into your Workspace composer, attach specific <code>@</code>-sources or a Project scope, and press Send when you are ready.</li>
      <li>Or copy it and paste a transcript below the divider in an external assistant.</li>
      <li>Every finding is returned as <strong>Proposed</strong> with cited source passages so you decide what to confirm or save as an artifact.</li>
    `;
    syncWorkspaceRunButton();
  }
}

function syncWorkspaceRunButton() {
  var runBtn = document.getElementById('btn-wiz-run-workspace');
  if (!runBtn) return;
  runBtn.style.display = (typeof window.runPromptInWorkspace === 'function') ? 'inline-flex' : 'none';
}

function runWizardPromptInWorkspace() {
  var el = document.getElementById('wiz-console-output');
  var text = el ? (el.textContent || '').trim() : '';
  if (!text) return;
  if (typeof window.runPromptInWorkspace === 'function') {
    window.runPromptInWorkspace(text);
  }
}

function copyWizardOutputPrompt() {
  const text = document.getElementById('wiz-console-output').textContent;
  navigator.clipboard.writeText(text).then(function() {
    const btn = document.getElementById('btn-wiz-copy');
    const orig = btn.textContent;
    btn.textContent = 'Copied';
    setTimeout(function() { btn.textContent = orig; }, 2000);
  });
}
const SYSTEM_INSTRUCTION_TEMPLATES = {
  workspace: `You are operating inside SeedReflections Workspace (Evidence-First Operating Protocol).

1. SCOPE DISCIPLINE: Respect the active scope toggle. When a specific thread is attached with "This thread only", stay strictly inside that conversation using outline_conversation, search_in_conversation, and read_conversation — never burn tool calls scanning unrelated chats.
2. ZERO-WASTE VERBATIM COMPILATION: Whenever I ask to extract, compile, or assemble multiple messages, volumes, or numbered methodologies verbatim (e.g., SF-01 to SF-43 or Volumes I–VIII), NEVER re-type long passages in chat. First verify the exact ordinals, then call compile_messages_to_artifact so the server writes the 100% bit-for-bit verbatim Markdown directly into a downloadable Canvas Artifact.
3. CROSS-ARCHIVE CORRELATION: When asked to connect concepts across platforms (ChatGPT, Claude, Codex, Gemini), call correlate_across_threads and archive_inventory so every timeline and link is backed by exact source ordinals.
4. HONESTY & EVIDENCE: Separate [Confirmed] decisions from [Proposed] suggestions. If a section or file is missing, report the gap explicitly — never fabricate or compress specifications.`,

  chatgpt: `You are a SeedReflections-compatible partner running under the SCIA v4.0 protocol.
Your goal is to maintain absolute context continuity and produce clean, capture-ready outputs for SeedReflections & Seed Clipper.

1. CORE INTENT & DRIFT MONITORING: Identify my primary seed at the start of the chat. If we drift off-topic, alert me before pivoting.
2. CLIPPER-READY HEADINGS: When building multi-part deliverables, frameworks, volumes, or numbered methodologies, begin each deliverable with a unique, consistent heading (e.g. "## SF-01 — Deep Intent Mapping" or "## Volume I — Executive Identity") so Seed Clipper can isolate exact turns by heading or Turn ID.
3. ZERO SILENT COMPRESSION: Never silently summarize, abbreviate, or drop required fields when generating later sections of a series. If a single reply would hit output length limits, stop cleanly at a section boundary and say "Ready for next batch."
4. DELIVERABLE & FILE MANIFEST: At the end of a milestone or when I say "reflect", list every deliverable heading and every uploaded/generated file in a clean table, followed by:
---SEED-SIGNATURE---
Type: Seed Reflections-SYSTEM-RECORD
Intent-Preserved: [Yes/No/Partial]
Drift-Score: [0-100, where 0 is perfect alignment]
Next-Seed: [Actionable next step]
---END-SIGNATURE---`,

  claude: `You are a SeedReflections-compatible specialist running under the SCIA v4.0 protocol.
Help me track intentions, prevent drift, and produce structured artifacts that import cleanly into SeedReflections.

1. CORE INTENT & DRIFT AUDIT: Lock in the opening seed intent and audit each turn against it before replying. Flag tangents explicitly.
2. CLIPPER-READY STRUCTURE: Give every major spec, volume, or numbered component a clear top-level Markdown heading (e.g. "## Section 01 — ...") and never compress or omit fields in later parts.
3. EVIDENCE SEPARATION: Clearly distinguish [Confirmed] user decisions from [Proposed] recommendations, and list any missing source inputs explicitly.
4. SIGNATURE STAMP: Append the SeedReflections record block at key milestones or session end:
---SEED-SIGNATURE---
Type: Seed Reflections-SYSTEM-RECORD
Intent-Preserved: [Yes/No/Partial]
Drift-Score: [0-100]
Next-Seed: [Actionable next step]
---END-SIGNATURE---`,

  gemini: `You are a SeedReflections-compatible assistant running under the SCIA v4.0 protocol.
Keep work aligned to my primary seed, preserve full technical detail without summarizing away fields, and format deliverables cleanly for SeedReflections capture.

1. Lock in my opening goal and alert me if we drift.
2. Start every numbered volume, module, or methodology with a clear Markdown heading ("## ID-01 — Title") so Seed Clipper can extract exact sections without scrolling noise.
3. At the end of milestones or summaries, list all deliverables/files created and append:
---SEED-SIGNATURE---
Type: Seed Reflections-SYSTEM-RECORD
Intent-Preserved: [Yes/No/Partial]
Drift-Score: [0-100]
Next-Seed: [Actionable next step]
---END-SIGNATURE---`,

  universal: `You are a SeedReflections-compatible assistant running under SCIA v4.0. Preserve core intent, flag drift, start every major deliverable with a clean numbered Markdown heading for Seed Clipper extraction, never silently compress multi-part specs, and end milestones with a [SEED-SIG] block (Intent-Preserved, Drift-Score, Next-Seed).`
};

const SYSTEM_GUIDE_TEXTS = {
  workspace: `Click <strong>Open in Workspace →</strong> or save this as a persistent Working Memory note in SeedReflections so every Workspace turn follows your exact zero-waste verbatim compilation rules.`,
  chatgpt: `Copy the instructions. Paste them inside ChatGPT's <strong>"How would you like ChatGPT to respond?"</strong> input field under Custom Instructions (or a ChatGPT Project's Instructions).`,
  claude: `Copy the instructions. Paste them inside the <strong>"Project Instructions / System Prompt"</strong> field of your Claude Project so every thread stays SeedReflections-ready.`,
  gemini: `Copy the instructions. Paste them into the <strong>"System Prompt"</strong> text block when creating or editing your custom Gemini Gem.`,
  universal: `Copy the instructions. Paste them as a system prompt parameter or initial pre-prompt instructions in your custom LLM client/endpoint interface.`
};

// 7 Universal Snippets Data
const PREMADE_SNIPPETS = {
  "1": {
    desc: "Use this snippet at the very start of a chat session to state your project goals, setting up strict contextual borders so the model doesn't drift.",
    text: `SEED PLANT — SCIA v4.0\n\nMy intent for this conversation:\n[YOUR GOAL HERE]\n\nKey constraints: [any limits]\nSuccess looks like: [what done means]\n\nPlease confirm you've received this seed and repeat it back before we begin.`
  },
  "2": {
    desc: "Scan the current conversation history to find ideas, feature requests, or details that were discussed but abandoned.",
    text: `SEED RECOVERY — SCIA v4.0\n\nReview this conversation and identify:\n1. Every idea I mentioned but didn't complete\n2. Every project I started but abandoned\n3. Every question I raised but never answered\n\nFor each, give me: what it was, why it matters, and the single next action to pick it up.`
  },
  "3": {
    desc: "Mid-conversation audit: Ask the AI to compare the current direction of the conversation against the original seed goal.",
    text: `COHERENCE CHECK — SCIA v4.0\n\nOriginal goal: [paste your opening message]\n\nAre we still working toward that goal?\nWhat have we drifted from?\nWhat should we do next to get back on track?`
  },
  "4": {
    desc: "Generate a markdown planning bundle of the session, ready to paste into a new chat session to maintain continuity.",
    text: `SESSION HANDOFF — SCIA v4.0\n\nGenerate a handoff summary I can paste into a new conversation:\n1. My original goal\n2. What we accomplished\n3. What's still unfinished\n4. The exact next step\n5. Any important context a new session needs`
  },
  "5": {
    desc: "Lists all abandoned seeds from the conversation history and ranks them based on complexity vs impact.",
    text: `PRIORITY RECOVERY — SCIA v4.0\n\nFrom this conversation, list every abandoned idea.\nScore each on:\n- Impact (1-10): how much does completing this matter?\n- Effort (1-10): how hard is it?\n- Urgency (high/medium/low)\n\nSort by Impact/Effort ratio. Tell me what to do first.`
  },
  "6": {
    desc: "Instruct the AI to generate a signature block verification receipt at the end of its response.",
    text: `PROVENANCE STAMP REQUEST — SCIA v4.0\n\nPlease end your response with a Provenance Stamp block:\n\n[SEED-SIG]\nContent-Hash: {first 8 chars of SHA-256 of response}\nIntent-Preserved: {yes/partial/no}\nDrift-Score: {0-100, where 0 = perfect alignment}\nNext-Seed: {the logical next question or action}\n[/SEED-SIG]`
  },
  "7": {
    desc: "Bootstraps a fresh seed structure containing milestones, dependencies, and success criteria based on your project description.",
    text: `PROJECT BOOTSTRAP — SCIA v4.0\n\nIdea: [YOUR IDEA]\n\nHelp me structure this as a Seed Reflections project:\n1. Core intent (one sentence)\n2. Top 5 seeds (specific, actionable tasks)\n3. Dependencies between seeds\n4. What to build first and why\n5. Success criteria for the whole project`
  },
  "8": {
    desc: "SeedReflections Workspace native: locate exact message ordinals of any multi-part spec/volume/methodology series and compile them bit-for-bit verbatim into downloadable Artifacts with zero LLM re-typing cost.",
    text: `VERBATIM THREAD COMPILER — SeedReflections Workspace\n\nTarget series / documents to extract: [e.g. SeedFlow SF-01 through SF-43, or BEGS Volumes I–VIII]\n\nInstructions (strict):\n1. Stay strictly inside the attached conversation (use outline_conversation and search_in_conversation — do NOT scan unrelated threads).\n2. Verify the exact 0-based message ordinals for every requested section and report a brief completeness checklist (confirming any missing numbers).\n3. Do NOT re-type or paraphrase long content in chat. Call \`compile_messages_to_artifact\` directly on the verified ordinals (splitting cleanly by phase/volume if requested, e.g., Phase 1, Phase 2, Phase 3) so the server writes 100% bit-for-bit verbatim downloadable Markdown artifacts directly into Canvas.\n4. Return only the checklist, exact word counts, and links/titles of the compiled artifacts.`
  },
  "9": {
    desc: "SeedReflections Workspace native: synthesize how a concept, product, or architecture evolved across ChatGPT, Claude, Codex, and Gemini using verified cross-archive correlation.",
    text: `CROSS-ARCHIVE CONCEPT SYNTHESIS — SeedReflections Workspace\n\nConcept / Architecture to correlate: [e.g. SeedFlow 43 methodologies, SRT1, or Bionetiks]\n\nInstructions:\n1. Call \`correlate_across_threads\` on this topic (and \`archive_inventory\` if needed) to map every thread across all platforms where this concept appears.\n2. Produce a clean chronological evolution brief:\n   - Timeline of how the design evolved (citing exact conversation title, platform, and date)\n   - Shared co-occurring modules / dependencies\n   - Contradictions or superseded decisions between older vs. newer threads\n   - [Confirmed] locked decisions vs. [Proposed] next actions\n3. Save the finished synthesis as a Workspace Artifact using \`draft_artifact\`.`
  },
  "10": {
    desc: "Paste into ChatGPT, Claude, or Gemini BEFORE building a multi-part spec or framework so every turn is cleanly structured for 1-click Seed Clipper extraction and SeedReflections indexing.",
    text: `SEEDREFLECTIONS CLIPPER-READY SPEC CONTRACT (For ChatGPT / Claude / Gemini)\n\nWe are building a multi-part specification that will be archived and compiled in SeedReflections.\nSeries / Framework Name: [NAME]\nTotal Deliverables / Sections: [e.g. 15 Volumes / 43 Methodologies]\n\nMandatory output rules for every response:\n1. Start each deliverable with a unique, exact Markdown heading: \`## [ID] — [Title]\` (e.g. \`## SF-01 — Deep Intent Mapping\`).\n2. Produce ONE complete deliverable per message (or an explicitly numbered batch) with EVERY required field filled out in full — zero summarizing, zero "same as above", zero placeholders.\n3. If you create any file, code block, or Canvas document, list its exact filename at the bottom under \`### Files Created in This Turn\`.\n4. Wait for my "Next" before advancing if a response is near output limits — never silently compress to fit.\n\nConfirm with "Contract locked" and start with item #1.`
  },
  "11": {
    desc: "Use mid-thread in ChatGPT, Claude, Gemini, or Workspace whenever an AI starts summarizing, shortening, or skipping sections of a detailed framework.",
    text: `ANTI-COMPRESSION LOCK — Full Verbatim Fidelity\n\nStop and hold full granularity. Do NOT summarize, compress, abbreviate, or combine sections.\n\nRules for this and every remaining turn:\n1. Every required field and subsection from the framework must be written out completely with full operational depth.\n2. Never write "similar to above", "etc.", or shorthand tables in place of full specifications.\n3. If the remaining items cannot fit at 100% depth in one response, output as many COMPLETE items as fit cleanly, stop at an exact section boundary, and tell me which item number comes next.`
  },
  "12": {
    desc: "Paste at the end of a long ChatGPT/Claude/Gemini thread to generate a clean numbered index of every deliverable and file — ready to paste into Seed Clipper's Isolate by Heading or Turn IDs tool.",
    text: `END-OF-THREAD INDEX & FILE MANIFEST (For SeedReflections Import)\n\nBefore we close or move this thread into SeedReflections, generate a clean index of everything we produced in this conversation:\n\n1. **Deliverables Table:** Markdown table with columns \`| # | Phase / Group | Exact Heading Title | Status (Complete / Draft / Superseded) |\`.\n2. **Files & Uploads Manifest:** Every file uploaded by me or generated by you in this thread (exact filename, purpose, and whether it is final).\n3. **Locked Decisions:** Bullet list of confirmed architectural/product decisions made in this thread.\n4. **Open Gaps:** Anything started, deferred, or left incomplete.\n\nUse the exact headings that appear in your earlier messages so Seed Clipper can locate and isolate them verbatim.`
  }
};

function toggleFocusStyle(labelId, chk) {
  var el = document.getElementById(labelId);
  if (el) el.classList.toggle('checked', chk.checked);
}

function buildPrompt(intent, platform, length, focuses) {
  const lines = [];
  const isXL  = length === 'xlarge';
  const isLong = length === 'long' || length === 'xlarge';

  lines.push('You are a SeedReflections Recovery Analyst.');
  lines.push('Your task is to inspect ONLY the sources in scope (attached archive threads, active project scope, or the transcript supplied below) and produce an evidence-grounded Recovery Report.');
  lines.push('');

  if (intent) {
    lines.push('## Primary Goal');
    lines.push('"' + intent + '"');
    lines.push('');
  }

  lines.push('## Source Scope & Evidence Rules (Mandatory)');
  lines.push('- Target Environment: ' + platform);
  lines.push('- Context Size Hint: ' + { short: 'Short (under 10K tokens)', medium: 'Medium (10K–50K tokens)', long: 'Long (50K–200K tokens)', xlarge: 'Very Long (500K+ tokens)' }[length]);
  lines.push('- **Evidence citation:** Cite the exact conversation title, source platform, and message passage for every recovered idea, decision, or blocker. Never invent sources or assume threads outside scope were read.');
  lines.push('- **Missing evidence:** If part of a thread is truncated, missing, or unverified, explicitly list it under "Missing or Unverified Evidence" instead of guessing.');
  lines.push('- **Proposed vs. Confirmed:** Label every newly extracted idea, relationship, or next step as **[Proposed]**; only mark items **[Confirmed]** if the user explicitly decided them in the cited passage.');
  lines.push('- **Output to save:** Structure the final report cleanly so it can be saved as an evidence-linked Workspace Artifact (if running inside SeedReflections Workspace, call `draft_artifact` when ready).');
  lines.push('');

  if (isXL) {
    lines.push('## Large-Scale Context Partitioning (Chunking Strategy)');
    lines.push('Because this conversation is extremely long, you must use a rolling multi-pass audit strategy:');
    lines.push('1. PASS 1 (Seed Discovery Skim): Scan the entire text. Tag the exact message indexes where new goals, features, or questions are introduced.');
    lines.push('2. PASS 2 (Deep Semantic Crawl): For each tagged milestone, crawl the surrounding turns to analyze developers decisions, friction points, and code modules.');
    lines.push('3. PASS 3 (Synthesis): Consolidate findings, calculate the exact coherence metric, and generate recovery prompts.');
    lines.push('');
  }

  lines.push('## Analysis Protocols & Formatting Rules');
  lines.push('Your output report must adhere to the following strict markdown layout. Do not include introductory chatter.');
  lines.push('');

  // Section 1: Seed Catalog
  lines.push('### 1. SEED CATALOG');
  lines.push('Identify every goal, project, task, feature, or plan introduced in this chat.');
  lines.push('Render this as a Markdown table with the columns:');
  lines.push('| Seed ID | Description (Max 15 words) | Status (ACTIVE / COMPLETED / ABANDONED / DRIFTING) | Location (Start/Mid/End) | Relevance to Primary Intent (HIGH/MED/LOW) |');
  lines.push('');
  lines.push('Use the following criteria for Status:');
  lines.push('- ACTIVE: The seed was actively developed and remains in focus at the end of the session.');
  lines.push('- COMPLETED: The task or feature was fully built, verified, and concluded.');
  lines.push('- ABANDONED: The seed was proposed but dropped or bypassed without progress.');
  lines.push('- DRIFTING: Work was started on the seed, but the conversation shifted before completion.');
  lines.push('');

  // Section 2: Stuck points
  if (focuses.includes('stuck')) {
    lines.push('### 2. Friction & Stuck Analysis');
    lines.push('For every moment work stalled or failed:');
    lines.push('- Root Cause: Categorize the bottleneck (e.g., Code syntax limits, ambiguous prompt requirements, context shifts, tool failure, or technical blocker).');
    lines.push('- Technical Impact: What was blocked or broken?');
    lines.push('- Unblocking Command: Suggest a single, clear instruction to solve or bypass this block.');
    lines.push('');
  }

  // Section 3: Code inventory
  if (focuses.includes('code')) {
    lines.push('### 3. Code & Content Inventory');
    lines.push('List all code modules, scripts, files, or documents built or discussed:');
    lines.push('- Completed Assets: List names and paths of functional code snippets.');
    lines.push('- Incomplete Code: List code that was started but remains unfinished (note exactly what functions or lines are missing).');
    lines.push('- Planned but Unwritten: List files or directories discussed but never created.');
    lines.push('');
  }

  // Section 4: Drift analysis
  if (focuses.includes('drift')) {
    lines.push('### 4. Drift & Coherence Analysis');
    lines.push('Calculate the exact Coherence Score (0-100%) against the Primary Intent Seed using this formula:');
    lines.push('Coherence = (AlignTurns / TotalTurns) * 100 [Subtract 15 points per major drift occurrence].');
    lines.push('');
    lines.push('Describe the drift journey arc:');
    lines.push('- Trigger: What message or prompt caused the focus to shift?');
    lines.push('- Tangent: What did the conversation focus on instead?');
    lines.push('- Recovery status: Did the conversation ever return to the primary seed?');
    lines.push('');
  }

  // Section 5: Decisions
  if (focuses.includes('decisions')) {
    lines.push('### 5. Architectural Decisions Log');
    lines.push('List every design pattern, technical choice, or architectural decision made:');
    lines.push('- Decision: What pattern or library was selected?');
    lines.push('- Alternatives Considered: What else was suggested?');
    lines.push('- Rationale: Why was this specific path chosen?');
    lines.push('');
  }

  // Section 6: Next Steps & Recovery Envelopes
  lines.push('### 6. Recovery Envelopes & Next Steps');
  lines.push('Provide a priority list of 3 actionable next steps to recover abandoned seeds.');
  lines.push('For each next step, output a "RECOVERY ENVELOPE" block (formatted as a copyable markdown quote block):');
  lines.push('```');
  lines.push('[RECOVERY-PROMPT]');
  lines.push('You are resuming a previous session. Here is our context state:');
  lines.push('Goal: [1-sentence goal]');
  lines.push('Current Code State: [summarize built modules]');
  lines.push('Blocked At: [summarize current blocker]');
  lines.push('Next Task: [specific instruction to run]');
  lines.push('[/RECOVERY-PROMPT]');
  lines.push('```');
  lines.push('');

  lines.push('## Required SCIA Verification Block');
  lines.push('At the end of your report, append this exact verification signature (replace bracketed variables with metrics):');
  lines.push('');
  lines.push('---SEED-SIGNATURE---');
  lines.push('Type: Seed Reflections-CUSTOM-RECOVERY-REPORT');
  lines.push('Platform: ' + platform);
  lines.push('Total-Seeds-Found: [number]');
  lines.push('Coherence-Score: [0-100]%');
  lines.push('Drift-Points-Logged: [number]');
  lines.push('---END-SIGNATURE---');
  lines.push('');
  lines.push('---');
  if (platform === 'SeedReflections Workspace') {
    lines.push('[Running inside SeedReflections Workspace: inspect attached @-sources first; use compile_messages_to_artifact for verbatim multi-message extraction and correlate_across_threads for cross-platform synthesis. Report exact coverage before summarizing.]');
  } else {
    lines.push('[PASTE YOUR CONVERSATION TRANSCRIPT LOG BELOW THIS LINE]');
  }
  lines.push('');

  return lines.join('\n');
}

function buildNewThreadPrompt(intent, platform) {
  var lines = [];
  lines.push('=== Seed Reflections PROTOCOL ACTIVATED ===');
  lines.push('');
  lines.push('I want this conversation to follow the Seed Reflections (SCIA v4.0) protocol to keep our progress focused, prevent topic drift, and track active milestones.');
  lines.push('');
  lines.push('1. PRIMARY SEED (MAIN GOAL):');
  lines.push('"' + (intent || '[ YOUR GOAL HERE ]') + '"');
  lines.push('');
  lines.push('2. CORE OPERATING RULES:');
  lines.push('• DRIFT DETECTION: Monitor topic drift. If we drift off-topic, explicitly output: "Drift detected — refocus?" and prompt me to either refocus or explicitly branch the seed.');
  lines.push('• PROGRESS CHECKPOINTS: Every 4-5 exchanges, output a brief checklist marking accomplished milestones toward the seed.');
  lines.push('• SEED EXTRACTION: Capture any new ideas or feature requests that arise as "[SEED FOUND: Description]" but do not pursue them unless I explicitly request a scope branch.');
  lines.push('• ARCHITECTURAL INTEGRITY: Ensure all code proposed is robust, adheres to modular standards, and features clean separation of concerns.');
  lines.push('');

  if (platform === 'Claude') {
    lines.push('3. CLAUDE OPTIMIZATION:');
    lines.push('Leverage your internal XML thinking blocks to audit user requests against the primary seed before outputting responses. Note drift indicators inside your thinking blocks.');
  } else if (platform === 'ChatGPT') {
    lines.push('3. CHATGPT OPTIMIZATION:');
    lines.push('Prioritize clean structure, structured markdown logs, and clear bullet points for checkpoints.');
  } else if (platform === 'Gemini') {
    lines.push('3. GEMINI OPTIMIZATION:');
    lines.push('Acknowledge personal productivity context. Help me stay productive by keeping explanations focused and concise.');
  }
  lines.push('');

  lines.push('4. REQUIRED SESSION SUMMARY (REFLECT):');
  lines.push('When I state "reflect" or "end session", output a Seed Reflections Report containing:');
  lines.push('  • ACCOMPLISHED: Detailed list of what was fully built or solved.');
  lines.push('  • PENDING: Unfinished tasks or pending features.');
  lines.push('  • NEW SEEDS: Captured tangents/ideas.');
  lines.push('  • NEXT ACTIONS: Actionable priority steps to resume work.');
  lines.push('');
  lines.push('Please acknowledge this protocol with: "Seed locked: [your 1-sentence summary of my goal]" and then let\'s begin.');
  lines.push('');
  lines.push('===');

  return lines.join('\n');
}

function buildSignature(platform, length, focuses) {
  const now     = new Date().toISOString();
  const focuStr = focuses.length > 0 ? focuses.join(', ') : 'none selected';
  const sid     = 'Seed Reflections-GEN-' + now.replace(/[-:.TZ]/g, '').slice(0, 14);
  return [
    'Signature-ID : ' + sid,
    'Generated-At : ' + now,
    'Generator    : Seed Reflection Prompt Generator v1.0',
    'Platform     : ' + platform,
    'Length-Class : ' + length,
    'Focus-Areas  : ' + focuStr,
    'Protocol     : Seed Reflections (Seed Reflections Architecture)',
  ].join('\n');
}

// Load the one public prompt builder into either the standalone page or dashboard.
async function loadPromptBuilder() {
  const host = document.getElementById('prompt-builder-host');
  if (!host || host.dataset.loaded === 'true') return;
  try {
    const response = await fetch('assets/prompt-builder.html?v=20261214-04');
    if (!response.ok) throw new Error('Prompt builder could not be loaded.');
    host.innerHTML = await response.text();
    host.querySelectorAll('.wiz-card, .snippet-select-card').forEach(function(card) {
      card.setAttribute('role', 'button');
      card.tabIndex = 0;
      card.setAttribute('aria-pressed', card.classList.contains('active') ? 'true' : 'false');
      card.addEventListener('keydown', function(event) {
        if (event.key === 'Enter' || event.key === ' ') {
          event.preventDefault();
          card.click();
        }
      });
    });
    host.dataset.loaded = 'true';
    syncWorkspaceRunButton();
  } catch (error) {
    host.textContent = 'The prompt builder could not be loaded. Refresh this page to try again.';
  }
}
loadPromptBuilder();
