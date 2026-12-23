<?php

// Runs the packaged BeforeUninstall.php of the coding framework against fake EspoCRM services.

namespace Espo\Core\Exceptions {
    class Error extends \RuntimeException {}
}

namespace Espo\Core {
    class Container
    {
        public function getByClass(string $class): object
        {
            return new $class();
        }
    }

    class InjectableFactory
    {
        public function create(string $class): object
        {
            return new $class();
        }
    }
}

namespace Espo\Core\Utils {
    class Metadata
    {
        public static array $data = [];

        public function get(string|array $path, mixed $default = null): mixed
        {
            $value = self::$data;
            foreach (is_array($path) ? $path : explode('.', $path) as $key) {
                if (!is_array($value) || !array_key_exists($key, $value)) {
                    return $default;
                }
                $value = $value[$key];
            }
            return $value;
        }
    }
}

namespace Espo\Entities {
    class LayoutSet
    {
        public function getId(): string { return 'fixture'; }
        public function getLayoutList(): array { return ['DehCase.detail']; }
    }

    class LayoutRecord
    {
        public static mixed $data = '[]';
        public function getData(): mixed { return self::$data; }
    }
}

namespace Espo\ORM {
    class Record
    {
        public function __construct(private array $values) {}
        public function get(string $name): mixed { return $this->values[$name] ?? null; }
        public function getId(): string { return $this->values['id']; }
        public function getValueMap(): \stdClass { return (object) $this->values; }
    }

    class EntityManager
    {
        /** @var array<string, list<array>> */
        public static array $records = [];

        public function getRDBRepositoryByClass(string $class): object
        {
            return new class($class) {
                public function __construct(private string $class) {}
                public function find(): array { return [new $this->class()]; }
                public function where(array $conditions): self { return $this; }
                public function findOne(): object { return new $this->class(); }
            };
        }

        public function getRDBRepository(string $type): object
        {
            return new class(self::$records[$type] ?? []) {
                private array $where = [];
                public function __construct(private array $rows) {}
                public function find(): array
                {
                    return array_map(fn (array $row) => new Record($row), $this->rows);
                }
                public function where(array $conditions): self
                {
                    $copy = clone $this;
                    $copy->where = $conditions;
                    return $copy;
                }
                public function count(): int
                {
                    return count(array_filter($this->rows, function (array $row): bool {
                        foreach ($this->where as $key => $expected) {
                            $value = $row[$key] ?? null;
                            if (is_array($expected) ? !in_array($value, $expected, true) : $value !== $expected) {
                                return false;
                            }
                        }
                        return true;
                    }));
                }
            };
        }
    }
}

namespace Espo\Tools\Layout {
    class LayoutProvider
    {
        public function get(string $scope, string $name): ?string { return null; }
    }
}

namespace {
    use Espo\Core\Exceptions\Error;
    use Espo\Core\Utils\Metadata;
    use Espo\Entities\LayoutRecord;
    use Espo\ORM\EntityManager;

    set_error_handler(function (int $severity, string $message, string $file, int $line): never {
        throw new ErrorException($message, 0, $severity, $file, $line);
    });

    require $argv[1];

    function uninstall(): void
    {
        (new BeforeUninstall())->run(new Espo\Core\Container());
    }

    function refused(string $expected, string $scenario): void
    {
        try {
            uninstall();
        } catch (Error $error) {
            if (str_contains($error->getMessage(), $expected)) {
                return;
            }
            throw new RuntimeException("$scenario: unexpected refusal: {$error->getMessage()}");
        }
        throw new RuntimeException("$scenario was not refused");
    }

    $base = [
        'entityDefs' => [
            'DehCase' => [
                'fields' => ['codingLevel1' => ['type' => 'link'], 'description' => ['type' => 'text']],
                'links' => ['codingLevel1' => ['type' => 'belongsTo', 'entity' => 'CCodingLevel1']],
            ],
            'CCodingLevel2' => [
                'fields' => ['codingLevel1' => ['type' => 'link']],
                'links' => ['codingLevel1' => ['type' => 'belongsTo', 'entity' => 'CCodingLevel1']],
            ],
        ],
    ];
    $automation = [
        'scopes' => [
            'BpmnFlowchart' => ['entity' => true],
            'Workflow' => ['entity' => true],
            'BpmnProcess' => ['entity' => true],
        ],
        'entityDefs' => [
            'BpmnFlowchart' => ['fields' => ['targetType' => [], 'isActive' => []]],
            'Workflow' => ['fields' => ['entityType' => [], 'isActive' => []]],
            'BpmnProcess' => ['fields' => [
                'target' => ['type' => 'linkParent'],
                'flowchart' => ['type' => 'link'],
                'status' => ['options' => ['Created', 'Started', 'Ended']],
            ]],
        ],
    ];
    $saving = [
        'id' => 'f1',
        'name' => 'Feedback saving',
        'targetType' => 'DehCase',
        'isActive' => true,
        'data' => ['list' => [['formula' => "record\\findMany('CCodingLevel1', 20)"]]],
    ];

    $previous = getcwd();
    $root = sys_get_temp_dir() . '/qfa-uninstall-guard-' . bin2hex(random_bytes(8));
    mkdir($root);
    chdir($root);
    try {
        Metadata::$data = $base;
        $picker = [['rows' => [[['name' => 'codingLevel1']]]]];
        foreach ([$picker, json_decode(json_encode($picker)), json_encode($picker)] as $data) {
            LayoutRecord::$data = $data;
            refused('layout set fixture', 'Layout Set field on a feedback layout');
        }
        LayoutRecord::$data = '[invalid';
        try {
            uninstall();
            throw new RuntimeException('Malformed layout JSON was silently accepted');
        } catch (JsonException $error) {
        }
        LayoutRecord::$data = '[{"rows":[[{"name":"description"}]]}]';
        uninstall();

        Metadata::$data = array_replace_recursive($base, ['clientDefs' => ['DehCase' => ['relationshipPanels' => [
            'codingLevel2' => ['selectHandler' => 'custom:handlers/qfa-coding-framework/coding-level2-by-level1'],
        ]]]]);
        refused('(custom:handlers/qfa-coding-framework/…) from clientDefs of DehCase', 'Feedback select handler');
        Metadata::$data['clientDefs']['DehCase']['relationshipPanels']['codingLevel2']['selectHandler'] =
            'custom:handlers/select-related/codingLevel2-by-codingLevel1';
        uninstall();

        Metadata::$data = array_replace_recursive($base, $automation);
        EntityManager::$records = ['BpmnFlowchart' => [$saving]];
        refused('Feedback saving', 'Active flowchart that reads coding records');
        EntityManager::$records['BpmnFlowchart'][0]['data'] = ['list' => [['formula' => "record\\findMany('CCodingLevel10', 1)"]]];
        uninstall();
        EntityManager::$records['BpmnFlowchart'][0] = ['isActive' => false] + $saving;
        EntityManager::$records['BpmnProcess'] = [['flowchartId' => 'f1', 'targetType' => 'DehCase', 'status' => 'Started']];
        refused('Drain or explicitly stop', 'Running process of an inactive coding flowchart');
        EntityManager::$records['BpmnProcess'][0]['status'] = 'Ended';
        uninstall();
        unset(Metadata::$data['entityDefs']['BpmnProcess']['fields']['flowchart']);
        refused('Cannot verify', 'Unknown BPM process shape with a coding flowchart');

        Metadata::$data = array_replace_recursive($base, $automation);
        EntityManager::$records = ['Workflow' => [[
            'id' => 'w1', 'name' => 'Code cleanup', 'entityType' => 'CCodingLevel2', 'isActive' => true,
        ]]];
        refused('Code cleanup', 'Active workflow targeting a coding entity');

        echo "Uninstall guard tests passed\n";
    } finally {
        chdir($previous);
        rmdir($root);
    }
}
