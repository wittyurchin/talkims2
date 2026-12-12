# TalkIMS — Product Brief

**Purpose:** Hackathon proof of concept / early MVP  
**Product direction:** A voice-first AI coworker for everyday business operations.

## 1. What we are building

TalkIMS gives an organisation one natural voice interface for its employees. An employee speaks to TalkIMS as they would speak to a colleague. TalkIMS recognises the person by their voice, understands what they need, brings in the right business specialist, performs the requested task and responds naturally by voice.

The important idea is not simply voice commands. **We are building voice employees that know the people they work with.** A human colleague recognises a familiar voice, remembers who they are speaking to and makes the interaction personal. TalkIMS should create that same feeling.

The first experience is a mobile-friendly web app. An Android app may come later; it is not required for the hackathon demonstration.

## 2. The experience

The intended interaction is straightforward:

1. An employee starts speaking in their normal language.
2. TalkIMS identifies the speaker from a previously enrolled voice profile and knows which employee it is speaking with.
3. It understands the request, including natural language and language-mixing.
4. The primary TalkIMS agent brings in the relevant specialist capability, such as Inventory or HR.
5. The specialist uses a business tool to retrieve information or perform an operation.
6. TalkIMS responds by voice, using the employee's name and relevant conversational context where appropriate.

The conversation should feel continuous and familiar, not like filling out a form or operating a command-line interface.

### Who uses it: hands-free, voice only

The primary users are floor workers (store, production, site) whose hands are busy. The device may be a general, shared one rather than a personal phone. So:

- **Everything works through voice.** No step may require signing in, tapping or typing first. There is no sign-in screen in the path to talking.
- **Voice recognition decides who the agent is talking to** and is enough for everyday work: greeting by name, and operations that only need to know who is speaking.
- **Sensitive operations ask for the employee's PIN in the conversation.** Applying for leave is one example. The employee can say the PIN, or type it on the keypad when TalkIMS is open on a mobile. Typing is optional, never required. The backend checks the PIN, never the LLM.
- If the voice is not recognised, the agent asks who they are, and a PIN confirms it before anything sensitive.

## 3. Voice and language are central

TalkIMS is being built for Indian workplaces. Employees may speak:

- Indian English
- Hindi
- Hinglish and other natural code-switching between English and an Indian language
- Regional Indian languages used by the people in the demonstration

Language support applies to the complete voice experience: understanding what the employee says, recognising the speaker, and responding in an appropriate language. Do not assume that an English-only speech or speaker model is sufficient for this product.

### Speaker recognition

Speaker recognition is a core product capability, not an optional enhancement. A small set of demo employees should be enrolled in advance using short voice samples. During a conversation, TalkIMS should compare the incoming speech with those enrolled profiles and identify the familiar speaker.

The purpose is **recognition and personalisation**, not biometric security or authentication. It lets the agent know who it is talking to, address them naturally and use their employee context. It must not be treated as proof of identity or as the mechanism that authorises sensitive actions. If the match is unclear, TalkIMS should avoid guessing the person's name and continue the conversation naturally.

The recognition approach must be tested across language changes. For example, the same employee may enrol in Hindi and later speak in English, or enrol in English and then speak in Hinglish. The system should aim to recognise the person, not the words or language they use.

## 4. Hackathon scope

Build a convincing end-to-end demonstration, not a complete enterprise platform.

**In scope:**

- A small set of seeded demo employees with names, roles and basic organisation context.
- Voice enrolment and speaker recognition for those employees.
- A mobile-friendly voice interface with natural speech input and spoken responses.
- One primary agent that can route requests to a small number of specialist capabilities.
- At least two demonstrable business workflows, preferably across Inventory and HR. Examples: check stock or raise a material request; check leave balance or submit a leave request.
- Real tool execution against seeded, persistent mock business data. The demo should show that an operation actually happened, not merely that the agent described what it would do.
- Basic role/permission checks where a workflow requires them.

Use the existing TalkIMS voice and identity work wherever practical. A mock business system is sufficient for the demonstration; integration with a real ERP is not a prerequisite.

## 5. Cost and implementation principles

This is a low-cost proof of concept. Prefer open-source components, local CPU inference and small models where they provide adequate results. Avoid paid specialist services or dedicated GPU infrastructure unless testing shows they are necessary for the demo.

The current speaker-recognition candidate is **sherpa-onnx with a pretrained WeSpeaker embedding model**. sherpa-onnx provides the mechanics for enrolling speaker samples and identifying a speaker from a new utterance. The WeSpeaker ResNet34 model is a useful lightweight baseline to test, but its published model card is labelled English and describes training on VoxCeleb2. Do not assume that this makes it suitable for Hindi, Hinglish or regional Indian languages. Validate it with recordings from the actual demo speakers across the languages they use. If it performs poorly across languages, test another small, affordable model before committing to it.

Keep speech recognition, speaker recognition, reasoning and speech synthesis as distinct capabilities. Use the services already working in the project where they make sense; do not introduce a large abstraction or framework just to make every component replaceable. Keep recurring API and infrastructure costs low.

## 6. What we are not building

- A commercial, production-ready SaaS platform.
- A biometric security or voice-authentication product.
- A complete ERP, inventory, HR or accounting system.
- Mandatory integrations with Procurable or any other external ERP.
- A large collection of specialist agents or workflows.
- A generic agent platform, elaborate orchestration framework or production-scale infrastructure.
- Enterprise-grade compliance, device management, biometric lifecycle management or multi-region deployment.

These may be future considerations, but they are not reasons to delay the hackathon demonstration.

## 7. What success looks like

A demo employee speaks naturally in Hindi, Hinglish, English or a selected regional Indian language. TalkIMS recognises the familiar voice, addresses the employee naturally, understands the request, routes it to the right specialist, performs a real operation against the demo business data and speaks back the result.

The strongest demonstration is one coherent interaction that proves the central idea: **an AI coworker that recognises the people it works with and helps them get business work done through conversation.**

## Product decision rule

When choosing between more architecture and a working user experience, choose the working user experience. Reuse what already works, keep the implementation small and low-cost, and add complexity only when it is necessary to make the demonstration succeed.

## Technical references for the speaker-recognition candidate

- [sherpa-onnx speaker identification example](https://github.com/k2-fsa/sherpa-onnx/blob/master/python-api-examples/speaker-identification-with-vad-non-streaming-asr.py)
- [sherpa-onnx speaker-identification model list](https://k2-fsa.github.io/sherpa/onnx/speaker-identification/apk.html)
- [WeSpeaker ResNet34-LM model card](https://huggingface.co/Wespeaker/wespeaker-voxceleb-resnet34-LM)
