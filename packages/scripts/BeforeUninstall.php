<?php

use Espo\Core\Container;
use Espo\Core\Exceptions\Error;
use Espo\Core\InjectableFactory;
use Espo\Core\Utils\Metadata;
use Espo\Entities\LayoutRecord;
use Espo\Entities\LayoutSet;
use Espo\ORM\EntityManager;
use Espo\Tools\Layout\LayoutProvider;

// Self-contained: during an upgrade EspoCRM may run this next to the new package's scripts.
class BeforeUninstall
{
    private string $name;
    /** @var list<string> */
    private array $entities;

    public function run(Container $container): void
    {
        $package = json_decode(
            (string) file_get_contents(__DIR__ . '/qfa-package.json'),
            true,
            512,
            JSON_THROW_ON_ERROR
        );
        $this->name = $package['name'];
        $this->entities = $package['entities'];
        if (file_exists($package['retention'])) {
            throw new Error("Resolve the existing {$this->name} retention backup before removal or upgrade.");
        }
        $metadata = $container->getByClass(Metadata::class);
        $entityManager = $container->getByClass(EntityManager::class);
        $this->checkSourceLayouts($container, $metadata, $entityManager);
        if (isset($package['client']['prefix'])) {
            $this->checkHandlers($metadata, $package['client']['prefix']);
        }
        $flowcharts = [];
        foreach (['BpmnFlowchart', 'Workflow'] as $type) {
            if (!$metadata->get(['scopes', $type, 'entity'])) {
                continue;
            }
            $fields = $metadata->get(['entityDefs', $type, 'fields'], []);
            $target = isset($fields['targetType']) ? 'targetType' : 'entityType';
            if (!isset($fields[$target], $fields['isActive'])) {
                throw new Error("Cannot verify {$this->name} automation dependencies for $type.");
            }
            foreach ($entityManager->getRDBRepository($type)->find() as $record) {
                $mentioned = in_array($record->get($target), $this->entities, true) ||
                    $this->mentions(json_encode($record->getValueMap(), JSON_THROW_ON_ERROR));
                if (!$mentioned) {
                    continue;
                }
                if ($record->get('isActive')) {
                    throw new Error(
                        "Deactivate $type \"{$record->get('name')}\" before removal or upgrade; " .
                        'it uses ' . implode(', ', $this->entities) . '.'
                    );
                }
                if ($type === 'BpmnFlowchart') {
                    $flowcharts[] = $record->getId();
                }
            }
        }
        if (!$metadata->get(['scopes', 'BpmnProcess', 'entity'])) {
            return;
        }
        $fields = $metadata->get(['entityDefs', 'BpmnProcess', 'fields'], []);
        if (
            !isset($fields['target']) ||
            ($flowcharts && !isset($fields['flowchart'])) ||
            ($fields['target']['type'] ?? null) !== 'linkParent' ||
            !in_array('Started', $fields['status']['options'] ?? [], true)
        ) {
            throw new Error("Cannot verify active {$this->name} BPM processes; inspect the installed Advanced Pack metadata.");
        }
        $processes = $entityManager->getRDBRepository('BpmnProcess');
        if (
            $processes->where(['targetType' => $this->entities, 'status' => 'Started'])->count() ||
            ($flowcharts && $processes->where(['flowchartId' => $flowcharts, 'status' => 'Started'])->count())
        ) {
            throw new Error("Drain or explicitly stop active BPM processes that use {$this->name} before removal or upgrade.");
        }
    }

    private function mentions(string $text): bool
    {
        foreach ($this->entities as $entity) {
            if (preg_match('/(?<![A-Za-z0-9_])' . preg_quote($entity, '/') . '(?![A-Za-z0-9_])/', $text)) {
                return true;
            }
        }
        return false;
    }

    private function checkHandlers(Metadata $metadata, string $prefix): void
    {
        foreach (['clientDefs', 'entityDefs'] as $category) {
            foreach ($metadata->get($category, []) as $scope => $definition) {
                if (!in_array($scope, $this->entities, true) && $this->usesPrefix($definition, $prefix)) {
                    throw new Error(
                        "Remove the {$this->name} handlers ({$prefix}…) from $category of $scope " .
                        'before removal or upgrade; otherwise its pickers stop working.'
                    );
                }
            }
        }
    }

    private function usesPrefix(mixed $value, string $prefix): bool
    {
        if (is_string($value)) {
            return str_starts_with($value, $prefix);
        }
        if (is_array($value)) {
            foreach ($value as $item) {
                if ($this->usesPrefix($item, $prefix)) {
                    return true;
                }
            }
        }
        return false;
    }

    private function checkSourceLayouts(
        Container $container,
        Metadata $metadata,
        EntityManager $entityManager
    ): void {
        $provider = $container->getByClass(InjectableFactory::class)->create(LayoutProvider::class);
        $sets = $entityManager->getRDBRepositoryByClass(LayoutSet::class)->find();
        foreach ($metadata->get('entityDefs', []) as $scope => $definition) {
            if (in_array($scope, $this->entities, true)) {
                continue;
            }
            $fields = [];
            foreach ($definition['links'] ?? [] as $name => $link) {
                if (in_array($link['entity'] ?? null, $this->entities, true) && isset($definition['fields'][$name])) {
                    $fields[] = $name;
                }
            }
            if (!$fields) {
                continue;
            }
            $layouts = array_unique(array_merge(
                ['detail', 'detailSmall', 'list', 'listSmall', 'filters', 'massUpdate', 'defaultSidePanel'],
                array_keys($metadata->get(['clientDefs', $scope, 'additionalLayouts'], []))
            ));
            foreach ($layouts as $name) {
                $raw = $provider->get($scope, $name);
                if ($raw !== null) {
                    $this->checkPicker(json_decode($raw, true, 512, JSON_THROW_ON_ERROR), $fields, "$scope.$name");
                }
            }
            foreach ($sets as $set) {
                foreach ($set->getLayoutList() as $name) {
                    if (!str_starts_with($name, $scope . '.')) {
                        continue;
                    }
                    $record = $entityManager->getRDBRepositoryByClass(LayoutRecord::class)
                        ->where(['layoutSetId' => $set->getId(), 'name' => $name])
                        ->findOne();
                    if ($record) {
                        $data = $record->getData();
                        if (is_string($data)) {
                            $data = json_decode($data, true, 512, JSON_THROW_ON_ERROR);
                        }
                        $this->checkPicker($data, $fields, $name . ' (layout set ' . $set->getId() . ')');
                    }
                }
            }
        }
    }

    private function checkPicker(mixed $value, array $fields, string $layout): void
    {
        if (is_object($value)) {
            $value = get_object_vars($value);
        }
        if (!is_array($value)) {
            return;
        }
        if (isset($value['name']) && in_array($value['name'], $fields, true)) {
            $this->refusePicker($value['name'], $layout);
        }
        foreach ($value as $key => $item) {
            if (is_int($key) && is_string($item) && in_array($item, $fields, true)) {
                $this->refusePicker($item, $layout);
            }
            $this->checkPicker($item, $fields, $layout);
        }
    }

    private function refusePicker(string $field, string $layout): never
    {
        throw new Error(
            "Remove the {$this->name} field $field from $layout before removal or upgrade; " .
            'keep the relationship and its data.'
        );
    }
}
