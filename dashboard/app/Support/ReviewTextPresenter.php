<?php

namespace App\Support;

/**
 * Defensively normalizes MACQAS review prose (PR Overview, Final Agent Comments,
 * and debate arguments) into clean human-readable text and concise bullet points,
 * stripping raw JSON strings, braces, and markdown ```json fences even on legacy SQLite rows.
 */
final class ReviewTextPresenter
{
    private const PREFERRED_TEXT_KEYS = [
        'final_comment',
        'summary',
        'comment',
        'message',
        'rationale',
        'overview',
        'description',
        'text',
        'takeaway',
    ];

    private const PREFERRED_POINT_KEYS = [
        'key_points',
        'points',
        'key_highlights',
        'highlights',
        'bullets',
        'notes',
        'issues',
        'findings',
    ];

    /**
     * Normalize all user-facing text fields inside an audit payload without mutating raw structure.
     *
     * @param  array<string, mixed>  $audit
     * @return array<string, mixed>
     */
    public static function normalizeAudit(array $audit): array
    {
        if (isset($audit['pr_overview']) && is_array($audit['pr_overview'])) {
            $ov = $audit['pr_overview'];
            $ov['summary'] = self::extractHumanText(
                $ov['summary'] ?? '',
                'Pull request quality review completed.',
            );
            $ov['key_highlights'] = self::extractPoints($ov['key_highlights'] ?? [], 5);
            $audit['pr_overview'] = $ov;
        }

        if (isset($audit['agent_final_comments']) && is_array($audit['agent_final_comments'])) {
            $normalizedComments = [];
            foreach ($audit['agent_final_comments'] as $entry) {
                if (! is_array($entry)) {
                    continue;
                }
                $rawComment = $entry['final_comment'] ?? '';
                $rawPoints = $entry['key_points'] ?? [];

                $embeddedPoints = self::looksJsonEncoded($rawComment)
                    ? self::extractPoints($rawComment, 4)
                    : [];

                $cleanComment = self::extractHumanText(
                    $rawComment,
                    'Review completed with no additional remarks.',
                );
                $points = self::extractPoints($rawPoints, 4);
                foreach ($embeddedPoints as $pt) {
                    if (count($points) >= 4) {
                        break;
                    }
                    if (strtolower($pt) !== strtolower($cleanComment)
                        && ! in_array(strtolower($pt), array_map('strtolower', $points), true)) {
                        $points[] = $pt;
                    }
                }

                $entry['final_comment'] = $cleanComment;
                $entry['key_points'] = $points;
                $normalizedComments[] = $entry;
            }
            $audit['agent_final_comments'] = $normalizedComments;
        }

        if (isset($audit['cross_examination']) && is_array($audit['cross_examination'])) {
            foreach ($audit['cross_examination'] as $idx => $msg) {
                if (is_array($msg) && array_key_exists('argument', $msg)) {
                    $audit['cross_examination'][$idx]['argument'] = self::extractHumanText(
                        $msg['argument'],
                        'Peer cross-examination completed.',
                    );
                }
            }
        }

        if (isset($audit['meta_arbitration']) && is_array($audit['meta_arbitration'])) {
            foreach ($audit['meta_arbitration'] as $idx => $arb) {
                if (is_array($arb) && array_key_exists('rationale', $arb)) {
                    $audit['meta_arbitration'][$idx]['rationale'] = self::extractHumanText($arb['rationale']);
                }
            }
        }

        return $audit;
    }

    /**
     * Extract clean human-readable text from strings, JSON/fenced blocks, or arrays.
     */
    public static function extractHumanText(mixed $value, string $fallback = ''): string
    {
        if ($value === null) {
            return $fallback;
        }

        if (is_string($value)) {
            $decoded = self::tryDecodeJson($value);
            if ($decoded !== null) {
                $extracted = self::extractHumanText($decoded, $fallback);

                return $extracted !== '' ? $extracted : $fallback;
            }

            $cleaned = self::stripJsonSyntax($value);

            return $cleaned !== '' ? $cleaned : $fallback;
        }

        if (is_array($value)) {
            if (! array_is_list($value)) {
                foreach (self::PREFERRED_TEXT_KEYS as $key) {
                    if (! empty($value[$key])) {
                        $extracted = self::extractHumanText($value[$key]);
                        if ($extracted !== '') {
                            return $extracted;
                        }
                    }
                }
                $parts = [];
                foreach ($value as $k => $v) {
                    if (in_array((string) $k, ['agent', 'stance', 'confidence', 'issues_raised'], true)) {
                        continue;
                    }
                    if (in_array((string) $k, self::PREFERRED_POINT_KEYS, true)) {
                        $pts = self::extractPoints($v, 3);
                        if (! empty($pts)) {
                            $parts[] = implode('; ', $pts);
                        }

                        continue;
                    }
                    $txt = self::extractHumanText($v);
                    if ($txt !== '') {
                        $parts[] = $k === 'files_modified' ? "Modified files: {$txt}" : $txt;
                    }
                }
                $joined = trim(implode('; ', $parts));

                return $joined !== '' ? $joined : $fallback;
            }

            $parts = [];
            foreach ($value as $item) {
                $txt = self::extractHumanText($item);
                if ($txt !== '') {
                    $parts[] = $txt;
                }
            }
            $joined = trim(implode('; ', $parts));

            return $joined !== '' ? $joined : $fallback;
        }

        $text = self::stripJsonSyntax((string) $value);

        return $text !== '' ? $text : $fallback;
    }

    /**
     * Extract up to $max concise, plain-text bullet points from strings, JSON blocks, or arrays.
     *
     * @return array<int, string>
     */
    public static function extractPoints(mixed $value, int $max = 4): array
    {
        if ($value === null) {
            return [];
        }

        if (is_string($value)) {
            $decoded = self::tryDecodeJson($value);
            if ($decoded !== null) {
                return self::extractPoints($decoded, $max);
            }
            $cleaned = self::stripJsonSyntax($value);
            if ($cleaned === '') {
                return [];
            }
            $rawParts = preg_split('/[;\r\n]+/', $cleaned) ?: [$cleaned];

            return self::dedupePoints($rawParts, $max);
        }

        if (is_array($value)) {
            $collected = [];
            if (! array_is_list($value)) {
                foreach (self::PREFERRED_POINT_KEYS as $key) {
                    if (! empty($value[$key])) {
                        $collected = array_merge($collected, self::extractPoints($value[$key], $max));
                    }
                }
                if (! empty($collected)) {
                    return self::dedupePoints($collected, $max);
                }
                foreach (self::PREFERRED_TEXT_KEYS as $key) {
                    if (! empty($value[$key])) {
                        $txt = self::extractHumanText($value[$key]);
                        if ($txt !== '') {
                            $collected[] = $txt;
                        }
                    }
                }

                return self::dedupePoints($collected, $max);
            }

            foreach ($value as $item) {
                $txt = self::extractHumanText($item);
                if ($txt !== '') {
                    $collected[] = $txt;
                }
            }

            return self::dedupePoints($collected, $max);
        }

        $txt = self::extractHumanText($value);

        return $txt !== '' ? [$txt] : [];
    }

    private static function looksJsonEncoded(mixed $value): bool
    {
        if (is_array($value)) {
            return true;
        }
        if (! is_string($value)) {
            return false;
        }
        $trimmed = ltrim($value);

        return str_starts_with($trimmed, '{')
            || str_starts_with($trimmed, '[')
            || str_contains($trimmed, '```')
            || preg_match('/"[A-Za-z_][A-Za-z0-9_-]*"\s*:/', $trimmed) === 1;
    }

    private static function tryDecodeJson(string $text): mixed
    {
        $trimmed = trim($text);
        if ($trimmed === '') {
            return null;
        }

        $candidate = $trimmed;
        if (preg_match('/```(?:json)?\s*(.*?)\s*```/is', $trimmed, $m) === 1) {
            $candidate = trim($m[1]);
        }

        if ($candidate === '') {
            return null;
        }

        if (! str_starts_with($candidate, '{') && ! str_starts_with($candidate, '[')) {
            if (preg_match('/"[A-Za-z_][A-Za-z0-9_-]*"\s*:/', $candidate) !== 1) {
                return null;
            }
            $brace = strpos($candidate, '{');
            $bracket = strpos($candidate, '[');
            $positions = array_filter([$brace, $bracket], static fn ($p) => $p !== false);
            if (empty($positions)) {
                return null;
            }
            $candidate = substr($candidate, (int) min($positions));
        }

        $decoded = json_decode($candidate, true);
        if (json_last_error() === JSON_ERROR_NONE && is_array($decoded)) {
            return $decoded;
        }

        $noTrailingComma = (string) preg_replace('/,\s*([}\]])/', '$1', $candidate);
        $decoded = json_decode($noTrailingComma, true);
        if (json_last_error() === JSON_ERROR_NONE && is_array($decoded)) {
            return $decoded;
        }

        return null;
    }

    private static function stripJsonSyntax(string $text): string
    {
        $cleaned = (string) preg_replace('/```(?:json)?\s*(.*?)\s*```/is', '$1', $text);
        $cleaned = str_replace(['```json', '```'], '', $cleaned);
        $cleaned = (string) preg_replace('/"[A-Za-z_][A-Za-z0-9_-]*"\s*:\s*/', '', $cleaned);
        $cleaned = str_replace(['{', '}', '[', ']'], ' ', $cleaned);
        $cleaned = (string) preg_replace('/(?:^|\s)"([^"]+)"(?=\s|[,;.]|$)/', ' $1', $cleaned);
        $cleaned = str_replace(['\\"', '\\n'], ['"', ' '], $cleaned);
        $cleaned = (string) preg_replace('/\s+/', ' ', $cleaned);

        return trim($cleaned, " \t\n\r\0\x0B\"'`,;:");
    }

    /**
     * @param  array<int, string>  $items
     * @return array<int, string>
     */
    private static function dedupePoints(array $items, int $max): array
    {
        $seen = [];
        $result = [];
        foreach ($items as $raw) {
            $clean = trim(self::stripJsonSyntax((string) $raw), " -•*\t\"'`,;");
            if ($clean === '') {
                continue;
            }
            $key = strtolower($clean);
            if (isset($seen[$key])) {
                continue;
            }
            $seen[$key] = true;
            $result[] = $clean;
            if (count($result) >= $max) {
                break;
            }
        }

        return $result;
    }
}
