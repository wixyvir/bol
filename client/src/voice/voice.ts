import type * as THREE from "three";
import type { CaptionMsg, ClientMessage, WelcomeMsg } from "../protocol";
import type { VoicePanel } from "../ui/voice";
import { remember, type VoiceFeature, wants } from "./choice";
import { MicError, type MicProblem, Microphone } from "./microphone";
import { Speaker } from "./speaker";

const PROBLEMS: Record<MicProblem, string> = {
  insecure: "The browser only allows the microphone on HTTPS pages. You can still type.",
  denied: "The browser blocks the microphone for this page. Allow it there, or keep typing.",
  missing: "No microphone found. You can still type.",
};

export interface VoiceActions {
  send(msg: ClientMessage): void;
  sendAudio(frame: ArrayBuffer): void;
  toast(text: string): void;
}

/** The two halves of voice, each optional: hearing bots, and talking instead of typing. */
export class Voice {
  private speaker: Speaker | undefined;
  private mic: Microphone | undefined;
  private opening = false;
  /** What the captions on screen are about. */
  private talkId = 0;
  private canTalk = false;
  private disposed = false;

  constructor(
    private readonly panel: VoicePanel,
    private readonly actions: VoiceActions,
  ) {
    panel.onToggle = (feature, on) => {
      remember(feature, on);
      if (feature === "listen") this.setListening(on);
      else void this.setTalking(on);
    };
  }

  /** The server says what it offers; the player's earlier choice applies again. */
  welcome(msg: WelcomeMsg): void {
    this.canTalk = msg.can_talk;
    this.panel.offer(msg.can_listen, msg.can_talk);
    if (msg.can_listen && wants("listen")) this.setListening(true);
    if (msg.can_talk && wants("talk")) void this.setTalking(true);
  }

  // ---------------------------------------------------------------- hearing bots

  say(speakerId: string, speechId: string, at: THREE.Object3D): void {
    this.speaker?.say(speakerId, `/api/speech/${speechId}`, at);
  }

  hush(speakerId: string): void {
    this.speaker?.hush(speakerId);
  }

  update(ears: THREE.Vector3, camera: THREE.Camera): void {
    this.speaker?.update(ears, camera);
  }

  private setListening(on: boolean): void {
    this.speaker?.dispose();
    this.speaker = on ? new Speaker() : undefined;
    this.actions.send({ type: "listen", active: on });
    this.show("listen", on);
  }

  // ---------------------------------------------------------------- talking

  /** The push-to-talk key goes down or up. */
  key(down: boolean): void {
    if (!down) {
      this.mic?.stop();
    } else if (this.mic) {
      this.talkId = this.mic.start();
    } else if (this.canTalk && !this.opening) {
      this.actions.toast("Turn on “Talk” next to the chat to speak with your voice.");
    }
  }

  caption(msg: CaptionMsg): void {
    if (msg.talk_id !== this.talkId) return;
    if (msg.state === "live") this.panel.caption(msg.text);
    else this.panel.caption(null);
    if (msg.state === "failed") this.actions.toast("Your words did not get through. Try again, or type.");
    if (msg.state === "nothing") this.actions.toast("Nothing heard. Hold V while you speak.");
  }

  private async setTalking(on: boolean): Promise<void> {
    if (!on) {
      this.mic?.close();
      this.mic = undefined;
      this.show("talk", false);
      return;
    }
    if (this.opening || this.mic) return;
    this.opening = true;
    try {
      const mic = await Microphone.open({
        onStart: (talkId) => {
          this.actions.send({ type: "talk", action: "start", talk_id: talkId });
          this.speaker?.duck(true);
          this.panel.caption("");
        },
        onAudio: (frame) => this.actions.sendAudio(frame),
        onStop: (talkId) => {
          this.actions.send({ type: "talk", action: "stop", talk_id: talkId });
          this.speaker?.duck(false);
          this.panel.writing();
        },
      });
      if (this.disposed || !wants("talk")) return mic.close(); // changed their mind meanwhile
      mic.onLost(() => {
        this.actions.toast("The microphone is gone. You can still type.");
        void this.setTalking(false);
      });
      this.mic = mic;
      this.show("talk", true);
    } catch (e) {
      console.warn("no microphone", e);
      remember("talk", false);
      this.show("talk", false);
      this.actions.toast(PROBLEMS[e instanceof MicError ? e.problem : "missing"]);
    } finally {
      this.opening = false;
    }
  }

  private show(feature: VoiceFeature, on: boolean): void {
    this.panel.set(feature, on);
  }

  dispose(): void {
    this.disposed = true;
    this.speaker?.dispose();
    this.mic?.close();
    this.speaker = this.mic = undefined;
  }
}
