// 相术：上传一张脸/手照片，后端在内存里跑识别小模型提取特征，
// 识别结果直接挂到右侧问答栏，不再让用户对着下拉框自己选五官。
//
// 识别不出来的项（耳形、发际、痣的位置）不硬猜；用户可以在「补充」里写清楚。
// 照片只用于这一次识别：不落盘、不进测算式，识别完就只剩内存里的预览。
import { useEffect, useRef, useState } from "react";

import "../../physiognomy.css";
import {
  analyzeVision,
  ApiError,
  type PhysiognomyChart,
  type VisionAnalysis,
} from "../../api";
import { CameraIcon } from "../icons";
import { ComplianceNote } from "../ComplianceNote";
import { clearPanel, readPanel, savePanel } from "./session";

type Subject = "face" | "palm";
type Phase = "idle" | "reading" | "error";

const SUBJECT_NAME: Record<Subject, "面相" | "手相"> = {
  face: "面相",
  palm: "手相",
};

const PHOTO_HINT: Record<Subject, string> = {
  face: "正脸、平视、光线均匀，额头和下巴都要露出来。照片只用于本次识别，不保存、不发给第三方。",
  palm: "手掌摊平、手指自然分开，从手腕到指尖完整入镜。照片只用于本次识别，不保存。",
};

const NOTE_HINT: Record<Subject, string> = {
  face: "例如：右眉尾有疤、左颊有痣、发际偏高、痣在左眼下",
  palm: "例如：无名指下有一道直纹、掌背有痣",
};

const MAX_IMAGE = 8 * 1024 * 1024;

interface Props {
  subject: Subject;
  onChart: (chart: PhysiognomyChart) => void;
  onClear: () => void;
}

export function PhysiognomyPanel({ subject, onChart, onClear }: Props) {
  // 特征存会话，切走再回来还在；照片不存，回来只显示上次的识别结果。
  const [saved] = useState(() => readPanel<PhysiognomyChart>(subject)?.chart ?? null);
  const [features, setFeatures] = useState<Record<string, string>>(() => saved?.features ?? {});
  const [note, setNote] = useState(() => saved?.note ?? "");
  const [photo, setPhoto] = useState<string | null>(null);
  const [analysis, setAnalysis] = useState<VisionAnalysis | null>(null);
  const [phase, setPhase] = useState<Phase>("idle");
  const [error, setError] = useState<string | null>(null);
  const fileRef = useRef<HTMLInputElement>(null);
  const alive = useRef(true);

  useEffect(() => {
    alive.current = true;
    return () => {
      alive.current = false;
    };
  }, []);

  useEffect(
    () => () => {
      if (photo) URL.revokeObjectURL(photo);
    },
    [photo],
  );

  const entries = Object.entries(features);
  const count = entries.length;

  // 识别到几项就挂几项：问答栏的盘面标签实时跟着变，用户知道现在问的是哪一组特征。
  useEffect(() => {
    if (count === 0) {
      clearPanel(subject);
      onClear();
      return;
    }
    const next: PhysiognomyChart = {
      kind: "physiognomy",
      subject: SUBJECT_NAME[subject],
      features,
      note: note.trim() || undefined,
    };
    savePanel(subject, next, {});
    onChart(next);
    // features/note 每次渲染都是新对象，只按内容变化触发
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [JSON.stringify(features), note, subject]);

  const showPhoto = (file: File) => {
    if (photo) URL.revokeObjectURL(photo);
    setPhoto(URL.createObjectURL(file));
  };

  const run = async (file: File) => {
    showPhoto(file);
    setPhase("reading");
    setError(null);
    setAnalysis(null);
    // 新照片开始识别时先撤掉旧结果，避免「新脸配旧特征」。
    setFeatures({});
    try {
      const result = await analyzeVision(file, subject);
      if (!alive.current) return;
      setAnalysis(result);
      setFeatures(result.features ?? {});
      setPhase("idle");
    } catch (err) {
      if (!alive.current) return;
      setPhase("error");
      setError(explainVisionError(err));
    }
  };

  const onFile = (event: React.ChangeEvent<HTMLInputElement>) => {
    const file = event.target.files?.[0];
    event.target.value = "";
    if (!file) return;
    if (!file.type.startsWith("image/")) {
      setPhase("error");
      setError("这个文件不是图片，传 JPG 或 PNG。");
      return;
    }
    if (file.size > MAX_IMAGE) {
      setPhase("error");
      setError("照片超过 8MB，压缩一下再传。");
      return;
    }
    void run(file);
  };

  const clear = () => {
    if (photo) URL.revokeObjectURL(photo);
    setPhoto(null);
    setAnalysis(null);
    setFeatures({});
    setError(null);
    setPhase("idle");
    if (fileRef.current) fileRef.current.value = "";
  };

  const buttonLabel =
    phase === "reading"
      ? "正在识别…"
      : photo || count > 0
        ? "换一张照片"
        : subject === "face"
          ? "拍照或选一张正脸照"
          : "拍照或选一张手掌照";

  return (
    <>
      <div className="ph-photo">
        {photo ? (
          <img className="ph-photo__img" src={photo} alt={`${SUBJECT_NAME[subject]}识别照片`} />
        ) : (
          <div className="ph-photo__empty" aria-hidden="true">
            <CameraIcon />
            <span>照片只做识别</span>
          </div>
        )}
        <div className="ph-photo__side">
          <input
            ref={fileRef}
            className="ph-photo__input"
            type="file"
            accept="image/*"
            onChange={onFile}
          />
          <button
            type="button"
            className="btn ph-photo__btn"
            onClick={() => fileRef.current?.click()}
            disabled={phase === "reading"}
          >
            <CameraIcon />
            {buttonLabel}
          </button>
          {photo && phase !== "reading" && (
            <button type="button" className="ph-photo__remove" onClick={clear}>
              移除照片和结果
            </button>
          )}
          <p className="ph-photo__note">
            照片在内存里识别，识别完即丢；不保存，也不上传第三方。
          </p>
        </div>
      </div>

      {phase === "reading" && (
        <p className="ph-status" role="status">
          正在识别{subject === "face" ? "脸型、眉眼、鼻口" : "掌形、掌纹"}…
        </p>
      )}
      {phase === "error" && error && (
        <p className="ph-status ph-status--bad" role="alert">
          {error}
        </p>
      )}

      {count > 0 && (
        <section className="ph-read" aria-label="自动识别的特征">
          <div className="ph-read__head">
            <span className="ph-read__title">识别到的特征</span>
            <span className="ph-read__from">
              {analysis ? `${analysis.label} · 自动提取` : "上次的结果"}
            </span>
          </div>
          <dl className="ph-read__list">
            {entries.map(([key, value]) => (
              <div key={key}>
                <dt>{key}</dt>
                <dd>{value}</dd>
              </div>
            ))}
          </dl>
          {analysis && analysis.notes.length > 0 && (
            <ul className="ph-read__notes">
              {analysis.notes.map((item) => (
                <li key={item}>{item}</li>
              ))}
            </ul>
          )}
          <p className="ph-read__privacy">
            {analysis?.privacy || "识别结果只存在本次会话里，照片没有保存。"}
          </p>
        </section>
      )}

      <p className="f-hint">{PHOTO_HINT[subject]}</p>

      <label className="f-field f-field--note">
        <span className="f-label">补充（识别不到的部位）</span>
        <input
          className="f-input"
          type="text"
          maxLength={80}
          value={note}
          placeholder={NOTE_HINT[subject]}
          onChange={(event) => setNote(event.target.value)}
        />
      </label>

      <p className="ph-status" role="status">
        {phase === "reading"
          ? "几秒就好。"
          : count === 0
            ? "传一张照片，识别结果会自动出现在这里，并同步到问答栏。"
            : `已识别 ${count} 项，已在问答栏。缺的项（耳、发际、痣）可以在「补充」里写。`}
      </p>
      {count > 0 && <ComplianceNote />}
    </>
  );
}

function explainVisionError(err: unknown): string {
  if (err instanceof ApiError) {
    if (err.status === 400) return err.message;
    if (err.status === 503) return "识别模型还没装好，稍后再试。";
    return `识别失败：${err.message}`;
  }
  return "照片没能识别。换一张光线均匀、主体完整的照片再试。";
}
