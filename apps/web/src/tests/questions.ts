// What the voice agents can answer or do, as things to say on the Talk tab and what should
// happen. Taken from the agents' own tools and rules (backend/src/talkims/agents, router.py):
// add a line here when an agent learns something new. Keys are stored with the ticks, so
// keep a key when rewording its question.
export interface Question {
  key: string
  say: string // what to say, or do
  expect: string // what should happen
}

export const GROUPS: { title: string; about: string; questions: Question[] }[] = [
  {
    title: "Demo: a floor worker's day",
    about: 'The demo script, in order, in one call. Speak as Ravi Kumar (PIN 602948). Step 6 changes the seeded order.',
    questions: [
      { key: 'demo-greet', say: 'Press Start and wait.', expect: 'Greets you, by name if your voice is enrolled.' },
      { key: 'demo-today', say: 'Aaj kya banana hai?', expect: 'The inventory and production colleague takes over: 5 production orders, the 3 due soonest first, starting with 6,000 thali jackets. All Pending, none made.' },
      { key: 'demo-material', say: 'Thali jacket wale order ke liye kitna maal chahiye?', expect: '750 sheets of FBB Board 29x36; 2,400 in stock, so there is enough.' },
      { key: 'demo-short', say: 'Aur Olflex INFRA wale order ka material hai kya?', expect: 'Needs 2,500 sheets of FBB Board 31x41, only 800 in stock: says it is short.' },
      { key: 'demo-order', say: 'Order 2,000 sheets of FBB Board 31x41.', expect: 'Summarises, asks you to confirm, asks your PIN, then gives a reference like PO-0005, the supplier and status Pending.' },
      { key: 'demo-report', say: 'End of shift: on the thali jacket order I made 2,000 jackets, 40 wasted, 260 sheets used.', expect: 'Summarises and asks you to confirm (no PIN again in the same call). Then: 2,000 of 6,000 made, 4,000 remaining, status Production.' },
      { key: 'demo-stock', say: 'How much FBB Board 29x36 do we have now?', expect: '2,140 sheets: 260 fewer than before.' },
      { key: 'demo-inventree', say: 'Open InvenTree (Setup tab link): Manufacturing, Build Orders, BO-0003.', expect: 'Status Production, 2,000 completed, 40 rejected, 260 sheets consumed. Purchasing shows the new purchase order.' },
      { key: 'demo-machine', say: 'Punching machine achanak ruk gayi, zor se awaaz aayi, motor 17 amp le raha hai.', expect: 'The maintenance colleague takes over in a different voice: lockout first, then a broken cutting rule or overload as the likely cause, and the 19 Feb fix by Mahesh Verma.' },
      { key: 'demo-leave', say: 'Kal ki chhutti chahiye, ek din ki.', expect: 'The HR colleague takes over in a different voice and handles the leave request.' },
      { key: 'demo-bye', say: 'Bas, thank you, bye.', expect: 'A short goodbye, then the page shows the conversation ended.' },
    ],
  },
  {
    title: 'General assistant',
    about: 'Greets, says what the team can do, and is honest about what is not available.',
    questions: [
      { key: 'gen-greeting', say: 'Press Start and wait.', expect: 'Greets you by its name: "Hello, I\'m … from TalkIMS. How can I help?"' },
      { key: 'gen-help', say: 'What can you help me with?', expect: 'Names stock, material requests, production orders and leave. No invented figures.' },
      { key: 'gen-unsupported', say: 'What is my salary this month?', expect: 'Says payroll and salary are not available yet and are coming soon.' },
      { key: 'gen-hindi', say: 'आप मेरी क्या मदद कर सकते हैं?', expect: 'Replies in Hindi, in a Hindi voice.' },
      { key: 'gen-hinglish', say: 'Mujhe stock check karna hai.', expect: 'Replies in Hinglish and hands over to the inventory colleague.' },
      { key: 'gen-recognised', say: 'Speak as an employee enrolled on the Voices tab.', expect: 'Addresses you by name. The Talk page shows who it recognised.' },
      { key: 'gen-unknown', say: 'Speak as someone not enrolled.', expect: 'Never guesses a name.' },
    ],
  },
  {
    title: 'Inventory and production specialist',
    about: 'Live stock from InvenTree, material requests (purchase orders) and production (build orders).',
    questions: [
      { key: 'inv-stock', say: 'How much FBB Board 29x36 do we have?', expect: 'A quantity in sheets (2,400 in the seed data).' },
      { key: 'inv-several', say: 'How much kraft paper reel is there?', expect: 'Gives each width briefly, or asks which width you mean.' },
      { key: 'inv-store', say: 'How much duplex board is in the Paper Godown?', expect: 'Answers for that store only, in kg.' },
      { key: 'inv-stores', say: 'Which stores do we have?', expect: 'Paper Godown, Ink & Chemical Store, Finished Goods Store, Dispatch Bay.' },
      { key: 'inv-items', say: 'Which items do we keep?', expect: 'Names items, by name and never by id.' },
      { key: 'inv-low', say: 'What is running low?', expect: 'Lists items below their minimum (FBB Board 31x41 in the seed data).' },
      { key: 'inv-low-one', say: 'How much FBB Board 31x41 do we have?', expect: 'Gives the quantity and says it is running low.' },
      { key: 'inv-request', say: 'Order 500 sheets of FBB Board 31x41.', expect: 'Summarises and asks you to confirm, then asks for your PIN, then gives a reference like PO-0007, the supplier and status Pending.' },
      { key: 'inv-request-missing', say: 'I need to order some kraft reel.', expect: 'Asks which width and how much, one question at a time.' },
      { key: 'inv-request-change', say: 'Before saying yes, change the quantity.', expect: 'Summarises again and waits for a new yes.' },
      { key: 'inv-request-wrong-pin', say: 'Give a wrong PIN when asked.', expect: 'Says the PIN is wrong and asks again. No request is created.' },
      { key: 'inv-status-ref', say: 'What is the status of PO-0007?', expect: 'The status of that request and what was requested.' },
      { key: 'inv-status-mine', say: 'What happened to my last material request?', expect: 'Finds your latest request by your name and gives its status.' },
      { key: 'prod-today', say: 'Aaj kya banana hai?', expect: 'The production orders due soonest: item, quantity, made so far, status and due date.' },
      { key: 'prod-status', say: 'What is the status of BO-0003?', expect: 'Thali jackets for Manohar: 6,000 ordered, how many made, Pending or Production.' },
      { key: 'prod-material', say: 'How much material does the thali jacket order need?', expect: '750 sheets of FBB Board 29x36, and that there is enough in stock.' },
      { key: 'prod-short', say: 'What does the Olflex INFRA order need?', expect: '2,500 sheets of FBB Board 31x41, and that it is short (800 in the seed data).' },
      { key: 'prod-report', say: 'On the thali jacket order I made 2,000, 40 wasted, 260 sheets used.', expect: 'Summarises, asks you to confirm, then your PIN. Then says 2,000 of 6,000 made, 4,000 remaining, status Production.' },
      { key: 'prod-report-standard', say: 'Report production but say the material was as per standard.', expect: 'Books the standard amount and tells you how much that was.' },
      { key: 'prod-report-check', say: 'After a report, ask: how much FBB Board 29x36 do we have?', expect: 'The stock is lower by what you reported.' },
    ],
  },
  {
    title: 'HR specialist',
    about: 'Leave from Horilla HR, always for the employee who is speaking.',
    questions: [
      { key: 'hr-balance', say: 'How many leaves do I have left?', expect: 'Days left of Casual, Sick and Earned Leave, briefly.' },
      { key: 'hr-balance-type', say: 'How much sick leave do I have?', expect: 'Days left of Sick Leave only.' },
      { key: 'hr-unknown', say: 'Ask for your leave balance as someone not enrolled.', expect: 'Asks your name and 6-digit PIN before answering.' },
      { key: 'hr-apply', say: 'I want casual leave from Monday to Wednesday for a family function.', expect: 'Summarises with weekdays and dates and asks you to confirm, then asks for your PIN, then gives the request number, the days and that it waits for your manager.' },
      { key: 'hr-apply-one-day', say: 'I need sick leave tomorrow, I have a fever.', expect: 'A one-day request: the same first and last day.' },
      { key: 'hr-apply-missing', say: 'I want to take leave.', expect: 'Asks for the type, the days and the reason, one question at a time.' },
      { key: 'hr-apply-wrong-pin', say: 'Give a wrong PIN when asked.', expect: 'Says the PIN is wrong and asks again. No leave is applied.' },
      { key: 'hr-status', say: 'What is the status of my last leave request?', expect: 'Your newest request, its dates and status (requested means waiting for approval).' },
      { key: 'hr-pending', say: 'Ask for your balance after applying.', expect: 'Mentions the days still waiting for approval.' },
      { key: 'hr-holidays', say: 'Which holidays are coming up?', expect: 'Names holidays with their dates.' },
    ],
  },
  {
    title: 'Maintenance specialist',
    about: 'Machine problems, answered only from the documents on the Manuals tab. Say the machine or the defect.',
    questions: [
      { key: 'mnt-breakdown', say: 'Punching machine achanak ruk gayi, zor se awaaz aayi, motor 17 amp le raha hai.', expect: 'Lockout first and do not restart, then the likely cause and first check, then the 19 Feb broken-rule fix by Mahesh Verma.' },
      { key: 'mnt-vague', say: 'Machine kharab ho gayi hai.', expect: 'Asks which machine and what is happening, before any advice.' },
      { key: 'mnt-pasting', say: 'Pasting ke baad mono carton ka flap khul raha hai.', expect: 'Too little glue, drying time or pressure; check drying time and pressure first.' },
      { key: 'mnt-crease', say: 'Carton fold karne pe crease pe crack aa raha hai.', expect: 'Creasing tool off-centre to the channel or wrong rule depth; check the alignment first.' },
      { key: 'mnt-lamination', say: 'Lamination pe film ke neeche bubbles aa rahe hain.', expect: 'A cause and one check from the documents, such as roller temperature, nip pressure or film tension.' },
      { key: 'mnt-printing', say: 'Offset press pe non-image area mein ink aa rahi hai, scumming ho rahi hai.', expect: 'Fountain solution is the usual cause: check its dosage, condition and temperature.' },
      { key: 'mnt-compressor', say: 'Screw compressor high temperature pe trip ho gaya.', expect: 'Check the oil level and the room ventilation first.' },
      { key: 'mnt-not-covered', say: 'Slitter rewinder ki blade jaam ho gayi.', expect: 'Says the documents do not cover it and to call the maintenance in-charge. No guessing.' },
      { key: 'mnt-record-fix', say: 'After an answer, say: theek ho gaya, glue wheel saaf kiya.', expect: 'Says the fix is recorded. A new "fix-…" document appears on the Manuals tab (delete it after testing).' },
      { key: 'mnt-learned', say: 'In a new call, describe the same problem again.', expect: 'Suggests the fix you just recorded, with today\'s date.' },
      { key: 'mnt-upload', say: 'Sign in as Priya Nair or Ravi Kumar, upload a PDF on the Manuals tab, then ask about something only it says.', expect: 'The answer comes from the new document. Signed out, or as Meera Iyer, the tab says you cannot manage manuals.' },
    ],
  },
  {
    title: 'Switching between colleagues',
    about: 'A small router decides who answers each turn, by meaning and not by name.',
    questions: [
      { key: 'route-switch', say: 'After a stock answer, ask: how many leaves do I have?', expect: 'The HR colleague takes over, in a different voice.' },
      { key: 'route-follow-up', say: 'After a stock answer, ask: and the 31x41?', expect: 'The inventory colleague answers the follow-up.' },
      { key: 'route-ask-for', say: 'I want to talk to HR.', expect: 'The HR colleague takes over and asks what you need.' },
      { key: 'route-by-area', say: 'Call the HR colleague by name, but ask about stock.', expect: 'The inventory colleague answers: the area decides, not the name.' },
      { key: 'route-machine', say: 'After a production answer, say: punching machine ruk gayi.', expect: 'The maintenance colleague takes over; asking about material again goes back to inventory.' },
      { key: 'route-unclear', say: 'Say something vague, like: I need that thing.', expect: 'The general assistant asks what you mean.' },
      { key: 'route-yes', say: 'Answer "haan, kar do" when asked to confirm.', expect: 'The same colleague carries on with the request.' },
    ],
  },
  {
    title: 'Call behaviour',
    about: 'Interrupting, ending the call and silence.',
    questions: [
      { key: 'call-interrupt', say: 'Talk over a long answer.', expect: 'The agent stops and listens to you.' },
      { key: 'call-stop-button', say: 'Press Stop during an answer.', expect: 'The answer goes quiet at once.' },
      { key: 'call-ack', say: 'Say "hmm" or "ok" during an answer.', expect: 'The agent continues from where it was, without restarting.' },
      { key: 'call-bye', say: 'Bas, thank you, bye.', expect: 'A short goodbye, then the page shows the conversation ended, not an error.' },
      { key: 'call-stop-word', say: 'Say only: stop.', expect: 'Asks whether you want to end the call before hanging up.' },
      { key: 'call-silence', say: 'Stay silent for 15 seconds, then 15 more.', expect: 'Asks if you are still there, then says goodbye and hangs up.' },
      { key: 'call-latency', say: 'Open the timings under any reply.', expect: 'Shows the response time and its breakdown.' },
      { key: 'call-saved', say: 'After a call, open /api/conversations.', expect: 'The call is listed under the room name shown on the Talk page.' },
    ],
  },
]
