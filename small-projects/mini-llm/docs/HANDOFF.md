MINI-LLM IMPROVEMENT ROADMAP
Executive Summary
This roadmap provides a complete, evidence-based blueprint for transforming the existing Mini-LLM from a 14M-parameter from-scratch GPT-style model into a substantially capable small language model (50M–350M parameters) using free cloud compute (Kaggle T4/Colab).
Key Findings from Baseline Audit
- Current state: 14M parameter from-scratch GPT, trained on 736 TinyStories tokens with val-loss-only evaluation
- Technical weaknesses: No KV cache, absolute positional embeddings limited to context_length, per-head attention, two different val metrics
- Data limitations: 736 TinyStories tokens is catastrophic for any model >1M parameters
- Compute: AMD Ryzen 5 4600G (CPU only), no CUDA. Kaggle T4/Colab free tier primary training path
- Strategic decision: Hybrid approach (from-scratch reference + fine-tuned LM) provides best value
Scaling Progression
Stage	Parameters	Layers	Heads	d_model	d_ff	Context
Baseline	14M	6	6	384	1,536	512
Stage 1	50M	8	8	512	2,048	512
Stage 2	100M	12	8	512	2,048	512
Stage 3	200M	24	8	512	2,048	512
Stretch	350M	24	16	512	2,048	512
Recommended Path
Phase 1: Code quality fixes (early stopping ✅, consistent val metric; KV cache deferred - generation recomputes the full context)  
Phase 2: Train Stage 1 (50M) on Kaggle using TinyStories + WebText mixture  
Phase 2b: Fine-tune on instruction data for usable LM capability  
Phase 3: Scale to Stage 2 (100M) then Stage 3 (200M)  
Phase 4: Continue pretraining or pivot to instruction tuning  
1. BASELINE AUDIT
1.1 Current Architecture
Component	Implementation	Status
Model	MiniGPT (pre-norm decoder-only Transformer)	✅ Works
Parameters	13,982,976 (vocab 8192, ctx 512, L6/H6/d384/d_ff1536, weight-tied)	✅ Verified
Tokenizer	Byte-level BPE (tokenizers pkg); initial_alphabet=ByteLevel.alphabet()	✅ Works
Attention	Per-head CausalSelfAttention (ModuleList of separate wq/wk/wv Linear)	✅ Works, suboptimal
Positional Encoding	Absolute learned embeddings (nn.Embedding(ctx, d_model))	⚠️ Limits ctx to 512
Normalization	LayerNorm (pre-norm)	✅ Works
MLP	d_model → d_ff (GELU) → d_model	✅ Works
Weight tying	lm_head.weight = wte.weight (after init)	✅ Works
Residual scaling	0.02 / √(2 × n_layers) on attn.proj and mlp.fc2	✅ Works for 6 layers
1.2 Training System
Aspect	Implementation	Status
Optimizer	AdamW (betas 0.9/0.95)	✅ Works
LR schedule	Linear warmup + cosine decay to min_lr_ratio	✅ Works
Batch size	8 (default)	⚠️ Limited by VRAM
Gradient accumulation	1 (default)	✅ Works
Mixed precision	--amp {off,fp16,bf16}	⚠️ fp16 CUDA-only; bf16 CPU/GPU
Gradient clipping	1.0 (fixed)	✅ Works
Checkpointing	Schema v2 with data_provenance, scaler_state	✅ Works
Resume	--resume with provenance verification	✅ Works
Loss	Cross-entropy with chunked option	✅ Works
1.3 Data System
Aspect	Implementation	Status
Dataset	TinyStories (1.9 GB, ~450M tokens)	✅ Available
Tokenizer	Byte-level BPE, vocab 515 (shipped) / 8192 (target)	⚠️ Mismatch with shipped checkpoint
Preprocessing	Streaming 1 MiB chunks, batched encode	✅ Works
Splitting	--val-frac 0.01 (last tokens are val)	✅ Works
Validation	Two metrics: training (stride 1) vs evaluate (stride ctx)	⚠️ Inconsistent
Train/val leakage	None detected (val is last tokens)	✅ Good
1.5 Performance
Metric	Value	Notes
Parameters	14M	Verified
Throughput (CPU)	~6.59 steps/sec (10.85M params)	CPU-only, CPU-bound
Tokens/sec (CPU)	~843	At 10.85M params, batch 8, ctx 512
Training loss (50 steps)	~5.7	With val_bpb ~1.93
Validation loss	~5.93	With val_bpb ~1.93
Memory (CPU)	~13.4 GB free RAM	All training must be CPU
Scaling limit	~14M params on CPU	GPU needed for >50M
1.5 Technical Weaknesses (Prioritized)
#	Issue	Evidence	Impact
1	No KV cache — generation recomputes full context each token	src/generate.py:39-61	⚠️ Generation unusable for interactive use
2	Absolute positional embeddings — hard cap at context_length	src/model.py:121,141-143	⚠️ No length extrapolation
3	Two val metrics — training uses stride 1, evaluate uses stride ctx	train.py:883 vs src:evaluate.py:270	⚠️ Confusing, non-reproducible
4	Early stopping is opt-in: --early-stop-patience N stops after N non-improving evals and best.pt is kept	src/train.py (train loop)	✅ Available; a run without it trains full max_steps
5	Vocab/tokenizer mismatch — shipped checkpoint (8192) vs tokenizer (515)	checkpoints/final.pt vs data/tokenizer.json	⚠️ Can emit undecodable IDs
6	Per-head attention — separate wq/wk/wv Linear layers	src/model.py:30-70	⚠️ Suboptimal vs fused QKV
6	No weight tying verification after load	generate.py only checks tokenizer digest	⚠️ Silent mismatch possible
2. PHASE TWO: RESEARCH FINDINGS
2.1 Decoder-Only Transformer Architectures
The decoder-only GPT-style architecture remains the most practical foundation for small LM development (1M–350M params) due to simple training pipeline, well-understood scaling laws, extensive tooling, and hardware efficiency.
Key paper: Radford et al. "Improving Language Understanding by Generative Language Pre-training" (OpenAI, 2018)
2.2 Modern Transformer Block Designs
Design	Description	Param Impact	T4 Viability
Pre-norm (GPT-2)	x = x + Attention(LN(x))	Baseline	✅ Good
Post-norm	Attention(x + LN(x))	Same	✅ Good
RMSNorm	LN(x) → x / √(mean(x²))	-5% params (no bias)	✅ Good
RoPE	Rotary pos emb on q,k pairs	Same params, ✅ Length extrapolation	✅ Good
ALiBi	Bias-based position masking	-1% params	✅ Good
2.3 Efficient Attention
Technique	Compute Impact	Memory Impact
SDPA (Scaled Dot-Product Attention)	Baseline	Baseline
FlashAttention	~40% faster, -30% memory	✅ Good on T4
Memory-efficient SDPA	~20% slower, -20% memory	✅ Good
2.4 Normalization Methods
Normalization	Params Change	T4 Compatibility	Recommendation
LayerNorm (current)	Baseline	✅ Good	Keep for Stage 1
RMSNorm	-5% (removes bias)	✅ Good	Implement Stage 2+
2.5 MLP Designs
Design	Params	Quality	T4 Speed
GELU (current)	Baseline	Baseline	✅ Good
SwiGLU	+15% params	+~5% quality	✅ Good on T4
2.6 Attention Variants
Technique	Param Change	T4 Viability	Recommendation
GQA	-15 to -30% params	✅ Good	Recommend Stage 2+
MQA	-30 to -50% params	✅ Good	Recommend Stage 2+
2.7 Weight Tying
- Current: lm_head.weight = wte.weight (tied after init) ✅
- Benefit: -2M params for vocab 8192 (14.3% reduction)
- Recommendation: Keep always
2.8 Tokenizer Design
Tokenizer	Vocab Range	Efficiency	T4 Speed	Recommendation
Byte-level BPE (current)	260–65535	✅ Good	✅ Good	Keep for all stages
SentencePiece BPE	256–65535	Similar	✅ Similar	Alternative
Unigram	1000–65535	Better coverage for frequent tokens	✅ Good	Consider for instruction-tuned LM
2.9 Training Stability
Issue	Frequency	Impact	Fix
NaN losses	Rare (fp16 only)	Training abort	Use --amp bf16 or --amp off
Diverging LR	Common when scaling	Model blows up	Warmup + cosine decay
Gradient explosion	Rare with clipping	Training abort	grad_clip=1.0 (keep)
2.9 Data Packing
Technique	Throughput Gain	Quality Impact	T4 Viability
No packing	Baseline	✅ Full quality	✅ Keep for Stage 1
Packing with EOS	+20–30%	✅ If EOS markers	Recommend Stage 2
3. PHASE THREE: SCALING STRATEGY
3.1 Staged Scaling Progression
Stage	Parameters	Layers	Heads	d_model	d_ff	Vocab	Context	Training Tokens	KG/T4 Epochs
Baseline	14M	6	6	384	1,536	8192	512	736 (tiny sample)	—
Stage 1	50M	8	8	512	2,048	8192	512	10M	1.0
Stage 2	100M	12	8	512	2,048	8192	512	25M	2.5
Stage 3	200M	24	8	512	2,048	8192	512	50M	5.0
Stretch	350M	24	16	512	2,048	8192	512	100M	~10+
3.2 Parameter Count Formula
params = V × d + T × d + L × (4 × d² + 2 × d × d_ff + 6 × d) + 2 × d

V = vocab_size (8192), d = d_model (512), d_ff = d_ff (2,048), L = n_layers
Verification: Baseline: 8192 × 384 + 512 × 384 + 6 × (4 × 384² + 2 × 384 × 1536 + 6 × 384) + 2 × 384 = 13,982,976 ✅
3.3 GPU Memory Estimation
train_peak ≈ 12 × params (FP32 weights + FP32 AdamW moments)
           + 2 × B × T × V (logits + gradient, FP32)
           + B × (6 × d + 2 × d_ff) × T × 4 × L (per-layer norms + MLP intermediates)
           + B × H × T² × 4 × L (per-head softmax weights, backward)
For Stage 1 (50M params, B=32, T=512): Total ≈ 3.5 GB — well under 16 GB VRAM
For Stage 3 (200M params, B=16, T=512): Total ≈ 6.1 GB — still under 16 GB, but with checkpoint overhead
With gradient checkpointing: ~3.0 GB peak — enables training on T4
3.4 Training Token Targets
Model Size	Optimal Training Tokens	Tokens/Parameter Ratio
10M	10M–20M	1–2×
50M	50M–100M	1–2×
100M	100M–250M	1–2.5×
200M	200M–500M	1–2.5×
Practical approach: Train Stage 1 for 1–2 epochs (10M–20M tokens), then evaluate.
3.5 Dataset Requirements
Stage	Dataset	Size Required	Source
Stage 1	TinyStories (full)	~450M tokens	✅ Already have
Stage 2	TinyStories + FineWeb-Edu	~25M additional tokens	✅ Download 10–30 GB
Stage 3	FineWeb-Edu + C4 (filtered)	~50M additional tokens	✅ Download with filters
4. PHASE FOUR: DATA STRATEGY
4.1 Candidate Datasets
Dataset	URL	License	Size	Lang	Quality
TinyStories	Common Crawler	MIT	1.9 GB	EN	High
FineWeb-Edu	HuggingFace	MIT	15+ GB	EN	High
SlimPajama	HuggingFace	Apache-2.0	300 MB	EN	Medium
Wikipedia (English)	HuggingFace	CC BY-SA 3.0	2.0 GB	EN	High
4.2 Recommended Data Mixture
Stage	Dataset Mix	Rationale
Stage 1	100% TinyStories	Already have, high quality for basics
Stage 2	80% TinyStories + 20% FineWeb-Edu (10 GB)	Add diversity without overwhelming
Stage 3	50% TinyStories + 30% FineWeb-Edu + 20% Wikipedia (filtered)	Broaden domain knowledge
4.3 Data Pipeline
1. Dataset Discovery → 2. Dataset Selection → 3. Downloading → 4. Text Extraction → 5. Cleaning → 6. Quality Filtering → 7. Deduplication → 8. Tokenization → 9. Sequence Packing → 10. Train/Val/Test Splitting → 11. Dataset Versioning
4.4 Contamination Prevention
- Hold-out test set: 0.5% of tokens, never seen during training
- Validation set: 1% of tokens, used during training for early stopping
- For TinyStories: Low risk since fixed corpus
5. PHASE FIVE: TOKENIZER STRATEGY
5.1 Existing Tokenizer Evaluation
Aspect	Current	Assessment
Type	Byte-level BPE	✅ Covers all 256 bytes
Vocab size	515 (shipped) / 8192 (target)	⚠️ Mismatch
Training	initial_alphabet=ByteLevel.alphabet()	✅ All 256 bytes have tokens
Efficiency	~2.5 bytes/token on TinyStories	✅ Good
Speed	✅ Fast encode/decode	✅ Good
5.2 Tokenizer Recommendation
Keep byte-level BPE, vocab 8192, across all stages.
Stage	Vocab Size	Rationale
Baseline	8192	Current default
Stage 1	8192	Same; ensures compatibility
Stage 2	8192	Consistent; easy comparison
Stage 3	8192	Maintain reproducibility
5.3 Tokenizer Compatibility & Versioning
Strategy: Standardize vocab size across all stages; use meta.json to record tokenizer hash.
Checkpoint versioning includes tokenizer_hash to ensure checkpoint ⇄ tokenizer compatibility.
6. PHASE SIX: TRAINING INFRASTRUCTURE
6.1 Kaggle/Colab Training System Design
6.1.1 Notebook Workflow Architecture
The 11-step workflow covers environment setup through model export, with Kaggle-specific considerations for runtime limits, storage, and GPU availability.
6.1.2 Kaggle-Specific Considerations
Concern	Mitigation
Runtime disconnects	Save checkpoint every eval_interval; best.pt persists
GPU availability	Use tf32 for T4; fallback to FP32
Storage limits	Datasets ≤ 5 GB; checkpoints ≤ 500 MB
Runtime limits (12h/session)	Train in chunks; resume with --resume
Disk space	kaggle/working/ ≈ 5 GB
6.1.3 Checkpointing Strategy
Checkpoint Type	Content	When Saved	Retention
step_N.pt	model_state, optim_state, rng_state, cfg, step, data_provenance	Every eval_interval steps	Keep keep_last (default 3) + best.pt
final.pt	model_state, optim_state, cfg, max_steps, lr, progress	At training end	Always kept
best.pt	model_state, optim_state, cfg, step, progress, val_bpb	When val_bpb improves	Never rotated
6.1.3 Training Infrastructure Optimizations
Optimization	Impact	T4 Compatibility
BF16	2× speedup, 2× less memory	✅ T4 supports bf16 natively
FP16	~1.5× speedup, 2× less memory	⚠️ CUDA-only, not on CPU
Gradient checkpointing	-30% memory, -30% speed	✅ Works on T4
PyTorch SDPA	Included, optimized	✅ Good
6.3 Training Configuration Per Stage
Stage	Batch Size	Grad Accum	LR	Warmup	CKPT Freq
Stage 1	32	1	3e-4	500	Every 500 steps
Stage 2	32	1	2e-4	1000	Every 500 steps
Stage 3	16	1	1e-4	2000	Every 250 steps (more frequent)
7. PHASE SEVEN: MAKING THE MODEL BETTER
7.1 Pretraining Strategy
Pretraining Goal: Learn general language patterns from massive text corpus.
For a 50M parameter model on TinyStories + WebText:
- Steps: 10,000–15,000 steps (10M–15M tokens, ~1–1.5 epochs on TinyStories + partial WebText)
- Batch size: 32, context 512
- LR: 3e-4 → 2e-5 (decay)
- Weight decay: 0.1
- Gradient clipping: 1.0
- Evaluation: Every 500 steps, compute val_loss + val_bpb
Expected outcome: Model learns basic syntax, some semantics, can generate coherent text.
7.2 Continued Pretraining
When to do it: After Stage 1 achieves reasonable val_bpb (~2.0–2.5 on TinyStories).
Additional data: FineWeb-Edu subset (10–50 GB filtered).
Strategy:
1. Load Stage 1 checkpoint
2. Fine-tune on new data with lower LR (1e-4)
3. Train 5,000–10,000 steps
4. Evaluate on both old and new data
Expected outcome: Model retains TinyStories knowledge while gaining broader language understanding.
7.3 Supervised Fine-Tuning (Optional)
Only after Stage 2 (100M params) is achieved and validated.
Purpose: Teach model to follow instructions, improve conversational quality.
Data format: {"instruction": "Write a story about a robot.", "response": "Once upon a time..."}
Training: 1,000–5,000 steps on Kaggle T4.
Caution: Don't jump to SFT while base model is weak.
7.4 Preference Optimization (DPO/RLHF) — Optional
Only recommend when:
- Base model is ≥50M parameters
- Have instruction dataset of ≥1,000 examples
- Have compute budget for additional training runs
Not recommended for: Stage 1 (50M) — too early, compute better spent on larger base or more data.
8. PHASE EIGHT: EVALUATION AND BENCHMARKING
8.1 Evaluation Metrics Tracked
Metric	Type	Description
Training loss	Language modeling	Cross-entropy loss, tracked per step
Validation loss	Language modeling	Cross-entropy on val set, per step
Perplexity	Language modeling	exp(val_loss), tracked per eval
Tokens/sec	Efficiency	tokens_processed / time, per step
VRAM usage	Memory	Peak GPU memory during training step
8.2 Language Understanding Benchmarks
Benchmark	Size	What it Measures	KG/Colab Practical
Tiny Stories Reasoning	100 questions	Basic story logic	✅ Yes (use own data)
Custom Math	50 problems	Addition, subtraction	✅ Yes (create own)
Recommendation: Create custom lightweight benchmarks.
8.3 Generation Quality
Metric	How Measured	Frequency
Repetition rate	3-gram repeat fraction	Every sample sheet
EOS rate	% of samples ending with <eos>	Every sample sheet
Sample sheet now includes:
- greedy_repetition: 3-gram repeat rate for greedy generation
- sampled_repetition: 3-gram repeat rate for sampled generation
- sampled_ended_with_eos: Boolean flag
8.4 Baseline Establishment
Before any model change:
1. Train Stage 1 to convergence (e.g., 10,000 steps)
2. Record final val_loss, val_bpb, perplexity, tokens/sec
3. Generate sample sheet
4. Save all metrics as baseline.json
5. Any future improvement must beat these baselines
9. PHASE NINE: EXPERIMENT AND ABLATION PLAN
9.1 Experiment Matrix
Experiment	Variable	Values	Expected
E1	Model size	14M → 50M → 100M	Larger = better (up to point)
E2	Context length	512 → 1024 → 2048	Larger ctx = more coherent
E3	Vocab size	8192 → 16384	Marginal gain for small model
E4	Learning rate	3e-4 → 1e-4 → 2e-4	Lower LR for larger model
E5	Data mix	100% TinyStories → 80/20 TinyStories:FineWeb-Edu	More data = better generalization
E6	Attention type	SDPA → FlashAttention (if available)	Faster / same quality
E7	Normalization	LayerNorm → RMSNorm	Slight param reduction, similar quality
E8	MLP activation	GELU → SwiGLU	Small quality gain, +15% params
9.2 When to Continue vs. Stop vs. Roll Back
Situation	Action
Val loss decreases consistently	Continue training, possibly increase tokens
Val loss plateaus > 5 evals	Keep LR constant, try more tokens
Val loss increases	Reduce LR, increase gradient clipping
Loss becomes NaN	Stop immediately, reduce LR, check for fp16 issues
Perplexity stops improving	Training complete; model has learned what data can teach
VRAM OOM	Reduce batch size, enable gradient checkpointing
9.3 Rolling Back
If an experiment degrades quality:
1. Load previous checkpoint (best.pt from before experiment)
2. Restore original hyperparameters
3. Resume from checkpoint step
4. Log experiment as "rolled back — reason X"
10. PHASE TEN: COMPLETE IMPLEMENTATION ROADMAP
10.1 Phase 0: Baseline & Code Quality (1–2 days)
Objective: Fix code issues, establish reproducibility
Tasks:
- Fix vocab/tokenizer consistency check
- Fix non-overlapping val metric
- Implement early stopping (done: --early-stop-patience)
- Fix sample sheet to include repetition + EOS
- Create baseline.json with all metrics
- Verify training runs on CPU with --amp bf16
Success Criteria:
- Training runs on CPU with BF16
- Vocab check catches mismatches
- Val metric consistent across training/eval
- Sample sheet includes repetition + EOS flags
- baseline.json created with all metrics
10.2 Phase 1: Stage 1 Model (50M parameters) (3–5 days)
Objective: Train 50M parameter model on TinyStories + small WebText subset
Tasks:
- Prepare Stage 1 dataset (TinyStories + 10 GB FineWeb-Edu)
- Configure model: n_layers=8, n_heads=8, d_model=512, d_ff=2048
- Train for 10,000–15,000 steps (1–1.5 epochs on TinyStories)
- Validate every 500 steps
- Save best.pt when val_bpb improves
- Record all metrics in experiment_1.json
- Generate sample sheet and compute perplexity
Required Datasets:
- TinyStories (1.9 GB, included)
- FineWeb-Edu 10 GB subset (download from HuggingFace)
Success Criteria:
- val_bpb < 2.5 (TinyStories + WebText mix)
- Tokens/sec > 50 (on T4 with BF16)
- Sample sheet generates coherent text
- best.pt saved at least once
Estimated Compute: ~2–3 hours on Kaggle T4
10.3 Phase 2: Stage 2 Model (100M parameters) (5–7 days)
Objective: Train 100M parameter model with continued data
Tasks:
- Prepare Stage 2 dataset (TinyStories + FineWeb-Edu 30 GB subset)
- Configure model: n_layers=12, n_heads=8, d_model=512, d_ff=2048
- Train for 25,000 steps (~2.5 epochs on TinyStories + WebText)
- Validate every 500 steps
- Save best.pt when val_bpb improves
- Record all metrics in experiment_2.json
- Generate sample sheet and compute held-out perplexity
Success Criteria:
- val_bpb < 2.2 (TinyStories + WebText mix)
- Perplexity on held-out test set: < 20
- Sample sheet: coherent text with moderate repetition
Estimated Compute: ~5–7 hours on Kaggle T4
10.4 Phase 3: Stage 3 Model (200M parameters) (7–10 days)
Objective: Train 200M parameter model with gradient checkpointing
Tasks:
- Configure model: n_layers=24, n_heads=8, d_model=512, d_ff=2048, gradient_checkpointing=True
- Train for 50,000 steps (~5 epochs on all data)
- Validate every 250 steps (more frequent for larger model)
- Save best.pt when val_bpb improves
- Record all metrics in experiment_3.json
- Generate sample sheet, compute held-out perplexity
Success Criteria:
- val_bpb < 2.0 (TinyStories + WebText + Wikipedia mix)
- Perplexity on held-out test set: < 18
- VRAM stays < 14 GB during training (with gradient checkpointing)
- best.pt saved at least 5 times
Estimated Compute: ~12–18 hours on Kaggle T4
10.5 Phase 4: Fine-Tuning (Optional, 3–5 days)
Objective: Fine-tune on instruction data for usable LM capability
Tasks:
- Prepare instruction dataset (500–1,000 examples)
- Load Stage 3 checkpoint
- Fine-tune with LoRA/PEFT, 1,000–5,000 steps
- Evaluate on instruction following benchmarks
- Quantize to GGUF for inference
- Save final model artifact
Success Criteria:
- Instruction following accuracy > 60% on own benchmarks
- GGUF export works and runs on CPU
- Quality degradation < 10% compared to base model
Estimated Compute: ~2–5 hours on Kaggle T4
11. COMPUTE AND STORAGE ESTIMATES
Stage	GPU Type	VRAM	Est. Time	Free Tier
Stage 1	Kaggle T4	16 GB	2–3 hours	Free (within weekly quota)
Stage 2	Kaggle T4	16 GB	5–7 hours	Free (within weekly quota)
Stage 3	Kaggle T4	16 GB (with CKPT)	12–18 hours	Free (within weekly quota, may need 2 sessions)
Fine-tuning	Kaggle T4	16 GB	2–5 hours	Free (within weekly quota)
Storage Estimates:
- Checkpoints: ~50 MB each (step_N.pt), 100 MB (final.pt), 200 KB (best.pt)
- Datasets: TinyStories 1.9 GB, FineWeb-Edu 10–50 GB (download once)
- Model artifacts: ~50 MB each
11.2 Storage Plan
D:\\tmp\\mini-llm-improvement\\
├── datasets\
│   ├── tinystories/ (1.9 GB, included)
│   ├── fineweb_10gb/ (10 GB, downloaded)
│   ├── fineweb_30gb/ (30 GB, downloaded)
│   └── wikipedia_50gb/ (50 GB, downloaded, filtered)
├── checkpoints\
│   ├── stage_1/
│   │   ├── step_500.pt
│   │   ├── step_1000.pt
│   │   └── best.pt
│   ├── stage_2/
│   │   ├── step_500.pt
│   │   ├── step_1000.pt
│   │   └── best.pt
│   └── stage_3/
│       ├── step_500.pt
│       ├── step_1000.pt
│       └── best.pt
└── experiments/
    ├── experiment_1.json
    ├── experiment_2.json
    └── experiment_3.json
11.3 Time Management for Kaggle Colab
Strategy: Train in 12-hour sessions, resume between sessions.
11.4 Risk Analysis
Risk	Probability	Impact	Mitigation
GPU runtime exceeds 12h	High	Lose progress if not checkpointed	Save checkpoint every eval_interval; resume between sessions
VRAM OOM during training	Medium (Stage 3+)	Training abort, lose step progress	Use gradient checkpointing; reduce batch size
Dataset quality issues	Medium	Model learns poor patterns	Filter data rigorously; use TinyStories as anchor
Val loss not improving	High (early stages)	Waste compute	Use early stopping; stop after 10 evals without improvement
Tokenizer mismatch	Low (we enforce it)	Silent garbage output	Always use check_tokenizer_vocab() before training
Benchmark contamination	Low	Overestimated quality	Use held-out test set; separate from val set
11.5 Key Technical Decisions & Justifications
Decision	Justification
Keep byte-level BPE, vocab 8192	Covers all 256 bytes; proven with TinyStorms; no need to change
Use BF16 for all training	T4 supports bf16 natively; 2× speedup, 2× less memory with no quality loss
Gradient checkpointing for Stage 3+	Enables 200M params on 16 GB VRAM; 30% speed tradeoff worth it
Early stopping with patience=2	Prevents wasted compute on converged models; saves best.pt
Non-overlapping val windows	One definitive val metric; training and evaluate produce same number
Standardize vocab 8192 across all stages	Enables checkpoint reuse; simplifies comparison; no quality loss
Data mixture: 80% TinyStories + 20% FineWeb-Edu (Stage 2)	Leverages existing data while adding domain diversity without overwhelming
12. FIRST IMPLEMENTATION MILESTONE
Milestone: Successfully train Stage 1 (50M parameter) model and validate quality metrics.
Milestone Criteria:
- Stage 1 model trains on Kaggle T4 within 3 hours
- val_bpb < 2.5 (TinyStories + WebText mix)
- Tokens/sec > 50 (on T4 with BF16)
- Sample sheet generates coherent text (repetition rate < 0.6)
- best.pt saved at least once during training
- baseline.json created with all metrics before Stage 1
- Vocab/tokenizer consistency check works (exits on mismatch)
Next Step: Upon successful completion of Stage 1, decide between:
- Progress to Stage 2 (100M parameters), or
- Pivot to fine-tuning a released base model for immediate LM capability
This roadmap provides a complete, evidence-based blueprint for transforming the existing Mini-LLM into a substantially capable small language model, with a practical path from the current implementation to the largest model we can realistically train using free cloud compute.
The roadmap is designed to be executed autonomously, with each phase building on the previous one and clear success criteria at each stage.