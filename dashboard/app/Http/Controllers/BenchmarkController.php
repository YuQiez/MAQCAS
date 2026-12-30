<?php

namespace App\Http\Controllers;

use App\Services\GitHubUserClient;
use App\Services\MacqasClient;
use Illuminate\Http\Client\RequestException;
use Illuminate\Http\JsonResponse;
use Illuminate\Http\RedirectResponse;
use Illuminate\Http\Request;
use Illuminate\Http\Response;
use Illuminate\View\View;

class BenchmarkController extends Controller
{
    public function __construct(
        private readonly MacqasClient $macqasClient,
        private readonly GitHubUserClient $githubClient,
    ) {}

    /**
     * GET /benchmarks — Benchmark Runner (Public Repo Mode + Dataset Mode) & Past Runs History.
     */
    public function index(Request $request): View
    {
        $token = (string) $request->session()->get('github_access_token', '');
        $hasLiveToken = $token !== '' && $token !== 'stub-local-oauth-token';
        $apiError = null;

        $allRepos = [];
        try {
            $rawRepos = $this->macqasClient->listRepositories();
            $seen = [];
            foreach ($rawRepos as $prof) {
                $full = (string) ($prof['repo_full_name'] ?? '');
                $key = strtolower($full);
                if ($full === '' || isset($seen[$key])) {
                    continue;
                }
                $seen[$key] = true;
                $allRepos[] = [
                    'full_name' => $full,
                    'branch' => (string) ($prof['branch'] ?? $prof['default_branch'] ?? 'main'),
                    'access_mode' => (string) ($prof['access_mode'] ?? 'writable'),
                    'is_external' => (bool) ($prof['is_external'] ?? false),
                ];
            }
        } catch (\Throwable $e) {
            $apiError = 'Unable to load initialized repositories: '.$e->getMessage();
        }

        // Prioritize public / external repos first in the dropdown
        usort($allRepos, static function (array $a, array $b): int {
            $aPub = ($a['access_mode'] === 'read_only_public' || $a['is_external']) ? 0 : 1;
            $bPub = ($b['access_mode'] === 'read_only_public' || $b['is_external']) ? 0 : 1;

            return $aPub <=> $bPub ?: strcmp($a['full_name'], $b['full_name']);
        });

        $selectedRepo = trim((string) $request->query('repo', ''));
        if ($selectedRepo === '' && ! empty($allRepos)) {
            $selectedRepo = $allRepos[0]['full_name'];
        }
        $selectedBranch = trim((string) $request->query('branch', ''));
        if ($selectedBranch === '') {
            foreach ($allRepos as $r) {
                if (strtolower($r['full_name']) === strtolower($selectedRepo)) {
                    $selectedBranch = $r['branch'];
                    break;
                }
            }
            if ($selectedBranch === '') {
                $selectedBranch = 'main';
            }
        }

        $recentPrs = [];
        if ($selectedRepo !== '' && str_contains($selectedRepo, '/') && $hasLiveToken) {
            [$owner, $repoName] = explode('/', $selectedRepo, 2);
            try {
                $recentPrs = $this->githubClient->listPullRequests($token, $owner, $repoName, null, 20);
            } catch (RequestException $e) {
                $apiError ??= 'Unable to fetch recent PRs from GitHub: '.$e->getMessage();
            } catch (\Throwable $e) {
                $apiError ??= 'Unable to fetch recent PRs: '.$e->getMessage();
            }
        }

        $datasets = [];
        try {
            $datasets = $this->macqasClient->listBenchmarkDatasets();
        } catch (\Throwable $e) {
            $apiError ??= 'Unable to load built-in datasets: '.$e->getMessage();
        }

        $runs = [];
        try {
            $runs = $this->macqasClient->listBenchmarks(30);
        } catch (\Throwable $e) {
            $apiError ??= 'Unable to load past benchmark runs: '.$e->getMessage();
        }

        $activeTab = (string) $request->query('mode', 'public_repo');
        if (! in_array($activeTab, ['public_repo', 'dataset'], true)) {
            $activeTab = 'public_repo';
        }

        return view('benchmarks.index', [
            'user' => $request->session()->get('macqas_user'),
            'repositories' => $allRepos,
            'selectedRepo' => $selectedRepo,
            'selectedBranch' => $selectedBranch,
            'recentPrs' => $recentPrs,
            'datasets' => $datasets,
            'runs' => $runs,
            'activeTab' => $activeTab,
            'hasLiveGithubToken' => $hasLiveToken,
            'apiError' => $apiError,
        ]);
    }

    /**
     * POST /benchmarks/run — Launch async read-only Public Repository benchmark.
     */
    public function runPublicRepo(Request $request): RedirectResponse
    {
        $validated = $request->validate([
            'repo_full_name' => ['required', 'string', 'regex:/^[^\/]+\/[^\/]+$/'],
            'branch' => ['nullable', 'string', 'min:1'],
            'pr_selection_mode' => ['nullable', 'in:latest,custom'],
            'latest_count' => ['nullable', 'integer', 'min:1', 'max:20'],
            'pr_numbers' => ['nullable', 'array'],
            'pr_numbers.*' => ['integer', 'min:1'],
            'manual_prs' => ['nullable', 'string'],
            'systems' => ['required', 'array', 'min:1'],
            'systems.*' => ['in:sast,single_llm,macqas'],
        ]);

        $repoFullName = (string) $validated['repo_full_name'];
        $branch = trim((string) ($validated['branch'] ?? 'main')) ?: 'main';
        $systems = array_values(array_unique($validated['systems']));
        $token = (string) $request->session()->get('github_access_token', '');
        $hasLiveToken = $token !== '' && $token !== 'stub-local-oauth-token';

        $prNumbers = [];
        $mode = (string) ($validated['pr_selection_mode'] ?? 'custom');
        if ($mode === 'custom' && ! empty($validated['pr_numbers'])) {
            $prNumbers = array_map('intval', $validated['pr_numbers']);
        } elseif (! empty($validated['manual_prs'])) {
            foreach (preg_split('/[\s,]+/', (string) $validated['manual_prs']) ?: [] as $part) {
                if (ctype_digit($part) && (int) $part > 0) {
                    $prNumbers[] = (int) $part;
                }
            }
        }

        if (empty($prNumbers) && $hasLiveToken) {
            $latestCount = (int) ($validated['latest_count'] ?? 5);
            [$owner, $repoName] = explode('/', $repoFullName, 2);
            try {
                $prs = $this->githubClient->listPullRequests($token, $owner, $repoName, null, min(20, max(1, $latestCount)));
                foreach (array_slice($prs, 0, $latestCount) as $pr) {
                    if (! empty($pr['number'])) {
                        $prNumbers[] = (int) $pr['number'];
                    }
                }
            } catch (\Throwable $e) {
                return redirect()
                    ->route('benchmarks.index', ['repo' => $repoFullName])
                    ->withErrors(['benchmark' => 'Failed to fetch PR numbers from GitHub: '.$e->getMessage()]);
            }
        }

        $prNumbers = array_values(array_unique(array_filter($prNumbers, static fn (int $n): bool => $n > 0)));
        if (empty($prNumbers)) {
            return redirect()
                ->route('benchmarks.index', ['repo' => $repoFullName])
                ->withErrors(['benchmark' => 'Select at least one PR or choose Latest 5 / 10 / 20 PRs.']);
        }

        try {
            $queued = $this->macqasClient->runPublicRepoBenchmark(
                repoFullName: $repoFullName,
                branch: $branch,
                prNumbers: $prNumbers,
                systems: $systems,
                githubAccessToken: $hasLiveToken ? $token : null,
            );
        } catch (RequestException $e) {
            return redirect()
                ->route('benchmarks.index', ['repo' => $repoFullName])
                ->withErrors(['benchmark' => 'Failed to start benchmark: '.$this->extractErrorMessage($e)]);
        } catch (\Throwable $e) {
            return redirect()
                ->route('benchmarks.index', ['repo' => $repoFullName])
                ->withErrors(['benchmark' => 'Failed to start benchmark: '.$e->getMessage()]);
        }

        $runId = (string) ($queued['run_id'] ?? '');

        return redirect()
            ->route('benchmarks.show', ['runId' => $runId])
            ->with('status', "Benchmark {$runId} started on {$repoFullName} (".count($prNumbers).' PR(s), read-only mode).');
    }

    /**
     * POST /benchmarks/run-dataset — Launch async ground-truth Labeled Dataset benchmark.
     */
    public function runDataset(Request $request): RedirectResponse
    {
        $validated = $request->validate([
            'dataset_id' => ['nullable', 'string'],
            'dataset_name' => ['nullable', 'string', 'max:120'],
            'dataset_file' => ['nullable', 'file', 'max:32768'],
            'uploaded_json' => ['nullable', 'string'],
            'max_samples' => ['nullable', 'integer', 'min:1', 'max:200'],
            'systems' => ['required', 'array', 'min:1'],
            'systems.*' => ['in:sast,single_llm,macqas'],
        ]);

        $systems = array_values(array_unique($validated['systems']));
        $maxSamples = (int) ($validated['max_samples'] ?? 20);
        $uploadedJson = null;
        $datasetName = trim((string) ($validated['dataset_name'] ?? ''));

        if ($request->hasFile('dataset_file') && $request->file('dataset_file')->isValid()) {
            $file = $request->file('dataset_file');
            $ext = strtolower((string) $file->getClientOriginalExtension());
            if ($ext === 'jsonl') {
                // Stream only the first $maxSamples JSONL lines so large 6+ MB datasets submit instantly.
                $lines = [];
                $handle = fopen((string) $file->getRealPath(), 'rb');
                if ($handle !== false) {
                    try {
                        while (($line = fgets($handle)) !== false && count($lines) < $maxSamples) {
                            $trimmed = trim($line);
                            if ($trimmed !== '') {
                                $lines[] = $trimmed;
                            }
                        }
                    } finally {
                        fclose($handle);
                    }
                }
                $uploadedJson = implode("\n", $lines);
            } else {
                $uploadedJson = (string) file_get_contents((string) $file->getRealPath());
            }
            if ($datasetName === '') {
                $datasetName = pathinfo($file->getClientOriginalName(), PATHINFO_FILENAME);
            }
        } elseif (! empty($validated['uploaded_json'])) {
            $uploadedJson = (string) $validated['uploaded_json'];
        }

        $datasetId = $uploadedJson === null ? ((string) ($validated['dataset_id'] ?? 'synthetic_python_prs')) : null;

        try {
            $queued = $this->macqasClient->runDatasetBenchmark(
                datasetId: $datasetId,
                datasetName: $datasetName !== '' ? $datasetName : $datasetId,
                uploadedJson: $uploadedJson,
                maxSamples: $maxSamples,
                systems: $systems,
            );
        } catch (RequestException $e) {
            return redirect()
                ->route('benchmarks.index', ['mode' => 'dataset'])
                ->withErrors(['benchmark' => 'Failed to start dataset benchmark: '.$this->extractErrorMessage($e)]);
        } catch (\Throwable $e) {
            return redirect()
                ->route('benchmarks.index', ['mode' => 'dataset'])
                ->withErrors(['benchmark' => 'Failed to start dataset benchmark: '.$e->getMessage()]);
        }

        $runId = (string) ($queued['run_id'] ?? '');

        return redirect()
            ->route('benchmarks.show', ['runId' => $runId])
            ->with('status', "Dataset benchmark {$runId} started (".($queued['total_samples'] ?? $maxSamples).' sample(s)).');
    }

    /**
     * GET /benchmarks/{runId} — Live Progress, Side-by-Side Comparison, Human Audit & Export.
     */
    public function show(string $runId, Request $request): View
    {
        try {
            $run = $this->macqasClient->getBenchmark($runId);
        } catch (RequestException $e) {
            if ($e->response && $e->response->status() === 404) {
                abort(404, 'Benchmark run not found.');
            }
            abort(502, 'Failed to load benchmark report from MACQAS Core API.');
        }

        $markdownExport = '';
        try {
            $markdownExport = $this->macqasClient->exportBenchmark($runId, 'markdown');
        } catch (\Throwable) {
            // Optional preview; export button still fetches live
        }

        return view('benchmarks.show', [
            'user' => $request->session()->get('macqas_user'),
            'run' => $run,
            'markdownExport' => $markdownExport,
        ]);
    }

    /**
     * GET /benchmarks/{runId}/progress — JSON proxy to FastAPI live benchmark progress.
     */
    public function progress(string $runId): JsonResponse
    {
        try {
            return response()->json($this->macqasClient->getBenchmarkProgress($runId));
        } catch (RequestException $e) {
            $status = $e->response?->status() ?? 502;

            return response()->json([
                'status' => 'failed',
                'error' => $this->extractErrorMessage($e),
            ], $status === 404 ? 404 : 502);
        } catch (\Throwable $e) {
            return response()->json([
                'status' => 'failed',
                'error' => $e->getMessage(),
            ], 502);
        }
    }

    /**
     * POST /benchmarks/{runId}/pause — Pause an active benchmark run.
     */
    public function pause(string $runId, Request $request): RedirectResponse|JsonResponse
    {
        return $this->handleControlAction($runId, 'pause', $request);
    }

    /**
     * POST /benchmarks/{runId}/resume — Resume a paused benchmark run.
     */
    public function resume(string $runId, Request $request): RedirectResponse|JsonResponse
    {
        return $this->handleControlAction($runId, 'resume', $request);
    }

    /**
     * POST /benchmarks/{runId}/stop — Stop an active or paused benchmark run cleanly.
     */
    public function stop(string $runId, Request $request): RedirectResponse|JsonResponse
    {
        return $this->handleControlAction($runId, 'stop', $request);
    }

    private function handleControlAction(
        string $runId,
        string $action,
        Request $request,
    ): RedirectResponse|JsonResponse {
        try {
            $payload = match ($action) {
                'pause' => $this->macqasClient->pauseBenchmark($runId),
                'resume' => $this->macqasClient->resumeBenchmark($runId),
                default => $this->macqasClient->stopBenchmark($runId),
            };
        } catch (RequestException $e) {
            $status = $e->response?->status() ?? 502;
            $msg = $this->extractErrorMessage($e);
            if ($request->expectsJson()) {
                return response()->json(['error' => $msg], $status);
            }

            return redirect()
                ->route('benchmarks.show', ['runId' => $runId])
                ->withErrors(['benchmark' => $msg]);
        } catch (\Throwable $e) {
            if ($request->expectsJson()) {
                return response()->json(['error' => $e->getMessage()], 502);
            }

            return redirect()
                ->route('benchmarks.show', ['runId' => $runId])
                ->withErrors(['benchmark' => $e->getMessage()]);
        }

        if ($request->expectsJson()) {
            return response()->json($payload);
        }

        $verb = match ($action) {
            'pause' => 'Paused',
            'resume' => 'Resumed',
            default => 'Stopped',
        };

        return redirect()
            ->route('benchmarks.show', ['runId' => $runId])
            ->with('status', "{$verb} benchmark {$runId}.");
    }

    /**
     * POST /benchmarks/{runId}/findings/{findingId}/audit — Save supported/hallucinated label.
     */
    public function auditFinding(string $runId, string $findingId, Request $request): RedirectResponse|JsonResponse
    {
        $validated = $request->validate([
            'label' => ['required', 'in:supported,hallucinated'],
        ]);

        try {
            $result = $this->macqasClient->auditBenchmarkFinding($runId, $findingId, (string) $validated['label']);
        } catch (RequestException $e) {
            $msg = 'Failed to save audit label: '.$this->extractErrorMessage($e);
            if ($request->expectsJson()) {
                return response()->json(['error' => $msg], 502);
            }

            return redirect()->route('benchmarks.show', ['runId' => $runId])->withErrors(['audit' => $msg]);
        }

        if ($request->expectsJson()) {
            return response()->json($result);
        }

        return redirect()
            ->route('benchmarks.show', ['runId' => $runId])
            ->with('status', "Marked finding {$findingId} as {$validated['label']} and updated metrics.");
    }

    /**
     * GET /benchmarks/{runId}/export?format=csv|markdown — Download CSV or Markdown table.
     */
    public function export(string $runId, Request $request): Response
    {
        $format = strtolower((string) $request->query('format', 'csv'));
        if (! in_array($format, ['csv', 'markdown'], true)) {
            $format = 'csv';
        }

        try {
            $body = $this->macqasClient->exportBenchmark($runId, $format);
        } catch (RequestException $e) {
            abort($e->response?->status() === 404 ? 404 : 502, 'Failed to export benchmark report.');
        }

        if ($format === 'markdown') {
            return response($body, 200, [
                'Content-Type' => 'text/markdown; charset=UTF-8',
                'Content-Disposition' => "attachment; filename=\"macqas-benchmark-{$runId}.md\"",
            ]);
        }

        return response($body, 200, [
            'Content-Type' => 'text/csv; charset=UTF-8',
            'Content-Disposition' => "attachment; filename=\"macqas-benchmark-{$runId}.csv\"",
        ]);
    }

    private function extractErrorMessage(RequestException $e): string
    {
        $detail = $e->response?->json('detail');
        if (is_string($detail) && $detail !== '') {
            return $detail;
        }

        return $e->getMessage();
    }
}
