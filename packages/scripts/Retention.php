<?php

namespace QfaExtension;

use RuntimeException;
use stdClass;

/**
 * Keeps uninstalled QFA entities as disabled scope stubs so EspoCRM never drops their tables.
 *
 * Restores the stubs byte-for-byte on reinstall, and refuses when an administrator changed them.
 */
final class Retention
{
    private readonly string $name;
    private readonly string $state;
    /** @var list<string> */
    private readonly array $files;

    /** @param array{name: string, retention: string, entities: list<string>} $package */
    public function __construct(array $package)
    {
        $this->name = $package['name'];
        $this->state = $package['retention'];
        $this->files = array_map(
            fn (string $entity) => 'custom/Espo/Custom/Resources/metadata/scopes/' . $entity . '.json',
            $package['entities']
        );
    }

    /** Reads the qfa-package.json written next to the lifecycle scripts by the builder. */
    public static function package(string $directory = __DIR__): array
    {
        $package = json_decode((string) file_get_contents($directory . '/qfa-package.json'), true, 512, JSON_THROW_ON_ERROR);
        if (
            !is_array($package) ||
            !is_string($package['name'] ?? null) ||
            !is_string($package['module'] ?? null) ||
            !is_string($package['retention'] ?? null) ||
            !is_array($package['entities'] ?? null) ||
            !$package['entities'] ||
            !array_is_list($package['entities']) ||
            array_filter($package['entities'], fn ($entity) => !is_string($entity) || !preg_match('/^[A-Z][A-Za-z0-9]*$/D', $entity)) ||
            !is_array($package['paths'] ?? null)
        ) {
            throw new RuntimeException('Invalid qfa-package.json; rebuild the extension.');
        }
        return $package;
    }

    public function assertRestorable(): bool
    {
        $raw = self::read($this->state);
        if ($raw === null) {
            return false;
        }

        $state = $this->object($raw);
        if (
            ($state->owner ?? null) !== $this->name ||
            ($state->format ?? null) !== 1 ||
            !isset($state->files) ||
            !$state->files instanceof stdClass ||
            array_keys(get_object_vars($state->files)) !== $this->files
        ) {
            throw new RuntimeException("Invalid {$this->name} retention backup; restore the verified backup first.");
        }

        foreach ($this->files as $path) {
            $record = $state->files->{$path};
            if (
                !$record instanceof stdClass ||
                !property_exists($record, 'original') ||
                !($record->original === null || is_string($record->original)) ||
                !is_string($record->retainedSha256 ?? null) ||
                !preg_match('/^[a-f0-9]{64}$/D', $record->retainedSha256)
            ) {
                throw new RuntimeException("Invalid {$this->name} retention entry: $path");
            }
            if ($record->original !== null) {
                $this->object($record->original);
            }

            $current = self::read($path);
            if (
                $current !== $record->original &&
                ($current === null || !hash_equals($record->retainedSha256, hash('sha256', $current)))
            ) {
                throw new RuntimeException(
                    "{$this->name} retention metadata was changed: $path" .
                    '. Reconcile it with the retention backup before reinstalling; nothing was overwritten.'
                );
            }
        }

        return true;
    }

    public function retain(): void
    {
        if (self::read($this->state) !== null) {
            throw new RuntimeException("A {$this->name} retention backup already exists; refusing to replace it.");
        }

        $retained = [];
        $state = (object) ['owner' => $this->name, 'format' => 1, 'files' => new stdClass()];
        foreach ($this->files as $path) {
            $original = self::read($path);
            $scope = $this->object($original ?? '{}');
            $scope->disabled = true;
            $retained[$path] = self::encode($scope);
            $state->files->{$path} = (object) [
                'original' => $original,
                'retainedSha256' => hash('sha256', $retained[$path]),
            ];
        }

        // Write the recovery record first so an interrupted write is recoverable.
        $this->write($this->state, self::encode($state));
        foreach ($retained as $path => $content) {
            $this->write($path, $content);
        }
    }

    public function restore(): void
    {
        if (!$this->assertRestorable()) {
            return;
        }
        $state = $this->object(self::read($this->state));
        foreach ($this->files as $path) {
            $original = $state->files->{$path}->original;
            if ($original !== null) {
                $this->write($path, $original);
            } elseif (is_file($path) && !unlink($path)) {
                throw new RuntimeException("Cannot remove owned {$this->name} retention file: $path");
            }
        }
        if (!unlink($this->state)) {
            throw new RuntimeException("Cannot remove restored {$this->name} retention backup.");
        }
    }

    private function object(string $content): stdClass
    {
        $value = json_decode($content, false, 512, JSON_THROW_ON_ERROR);
        if (!$value instanceof stdClass) {
            throw new RuntimeException("{$this->name} metadata must contain a JSON object.");
        }
        return $value;
    }

    private static function encode(stdClass $value): string
    {
        return json_encode(
            $value,
            JSON_PRETTY_PRINT | JSON_UNESCAPED_UNICODE | JSON_UNESCAPED_SLASHES | JSON_THROW_ON_ERROR
        ) . "\n";
    }

    private static function checkPath(string $path): void
    {
        for ($current = $path; $current !== '.'; $current = dirname($current)) {
            if (is_link($current)) {
                throw new RuntimeException('QFA extension will not follow a symbolic link: ' . $current);
            }
        }
        if (file_exists($path) && !is_file($path)) {
            throw new RuntimeException('QFA extension expected a regular file: ' . $path);
        }
    }

    private static function read(string $path): ?string
    {
        self::checkPath($path);
        if (!file_exists($path)) {
            return null;
        }
        $content = file_get_contents($path);
        if ($content === false) {
            throw new RuntimeException('Cannot read QFA extension metadata: ' . $path);
        }
        return $content;
    }

    private function write(string $path, string $content): void
    {
        self::checkPath($path);
        $directory = dirname($path);
        if (!is_dir($directory) && !mkdir($directory, 0775, true)) {
            throw new RuntimeException('Cannot create QFA extension metadata directory: ' . $directory);
        }
        $temporary = tempnam($directory, '.qfa-retention-');
        if ($temporary === false) {
            throw new RuntimeException('Cannot stage QFA extension metadata: ' . $path);
        }
        $mode = file_exists($path) ? fileperms($path) & 0777 : ($path === $this->state ? 0600 : 0644);
        try {
            if (
                file_put_contents($temporary, $content) !== strlen($content) ||
                !chmod($temporary, $mode) ||
                !rename($temporary, $path)
            ) {
                throw new RuntimeException('Cannot write QFA extension metadata: ' . $path);
            }
        } finally {
            if (is_file($temporary) && !unlink($temporary)) {
                throw new RuntimeException('Cannot clean staged QFA extension metadata: ' . $temporary);
            }
        }
    }
}
