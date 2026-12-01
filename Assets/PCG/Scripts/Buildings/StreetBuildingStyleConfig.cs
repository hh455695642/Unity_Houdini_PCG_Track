using System;
using System.Collections.Generic;
using UnityEngine;

namespace PCGBike.Buildings
{
    [Flags]
    public enum StreetBuildingFacadeMask
    {
        None = 0,
        Front = 1 << 0,
        SecondaryFront = 1 << 1,
        Side = 1 << 2,
        Rear = 1 << 3,
        // 素材适配约束：只有实例选中的首层外侧临街墙段可匹配。
        StreetSide = 1 << 4,
        All = Front | SecondaryFront | Side | Rear,
    }

    [Flags]
    public enum StreetBuildingFloorMask
    {
        None = 0,
        Ground = 1 << 0,
        Upper = 1 << 1,
        Roof = 1 << 2,
        All = Ground | Upper | Roof,
    }

    public enum StreetBuildingModuleHeightType
    {
        GroundFloor,
        TypicalFloor,
        Absolute,
        AttachmentBounds,
    }

    public enum StreetBuildingModuleGroup
    {
        GroundFacade,
        UpperFacade,
        SideRear,
        ConvexConcaveCorner,
        ColumnTrimCornice,
        RoofParapet,
        Attachments,
    }

    public enum StreetBuildingArcadeRole
    {
        Column,
        Beam,
        Soffit,
        Paving,
    }

    [Serializable]
    public sealed class StreetBuildingArcadeModule
    {
        [SerializeField] private GameObject _prefab;
        [SerializeField] private StreetBuildingArcadeRole _role;
        [SerializeField] private bool _enabled = true;
        [SerializeField, Min(.001f)] private float _weight = 1f;
        // Column uses its installed height. The other roles use their installed span.
        // A zero maximum leaves that dimension unrestricted.
        [SerializeField] private Vector2 _fitRange;
        [SerializeField] private Vector2 _depthRange;

        public GameObject Prefab => _prefab;
        public StreetBuildingArcadeRole Role => _role;
        public bool Enabled => _enabled;
        public float Weight => _weight;
        public Vector2 FitRange => _fitRange;
        public Vector2 DepthRange => _role is StreetBuildingArcadeRole.Soffit or StreetBuildingArcadeRole.Paving
            ? _depthRange : Vector2.zero;

        internal StreetBuildingArcadeModule(StreetBuildingArcadeRole role, GameObject prefab)
        {
            _role = role;
            _prefab = prefab;
        }
    }

    [Serializable]
    public sealed class StreetBuildingArcadeConfig
    {
        [SerializeField] private List<StreetBuildingArcadeModule> _modules = new();
        [SerializeField, HideInInspector] private bool _listMigrated;
        [SerializeField, HideInInspector] private GameObject _column;
        [SerializeField, HideInInspector] private GameObject _beam;
        [SerializeField, HideInInspector] private GameObject _soffit;
        [SerializeField, HideInInspector] private GameObject _paving;

        public StreetBuildingArcadeConfig() { }

        internal StreetBuildingArcadeConfig(GameObject column, GameObject beam, GameObject soffit, GameObject paving)
        {
            _column = column;
            _beam = beam;
            _soffit = soffit;
            _paving = paving;
        }

        private bool HasLegacyPrefabs => _column != null || _beam != null || _soffit != null || _paving != null;
        internal bool HasUnmigratedLegacyPrefabs => !_listMigrated && HasLegacyPrefabs;
        internal bool HasAuthoredData => _listMigrated || _modules.Count > 0 || HasLegacyPrefabs;
        public IReadOnlyList<StreetBuildingArcadeModule> Modules =>
            _listMigrated || _modules.Count > 0 || !HasLegacyPrefabs ? _modules : ReadLegacyModules();

        private List<StreetBuildingArcadeModule> ReadLegacyModules()
        {
            var modules = new List<StreetBuildingArcadeModule>(4);
            if (_column != null) modules.Add(new StreetBuildingArcadeModule(StreetBuildingArcadeRole.Column, _column));
            if (_beam != null) modules.Add(new StreetBuildingArcadeModule(StreetBuildingArcadeRole.Beam, _beam));
            if (_soffit != null) modules.Add(new StreetBuildingArcadeModule(StreetBuildingArcadeRole.Soffit, _soffit));
            if (_paving != null) modules.Add(new StreetBuildingArcadeModule(StreetBuildingArcadeRole.Paving, _paving));
            return modules;
        }

        // Compatibility accessor for callers inspecting single-candidate styles.
        // Building generation uses the full catalog and chooses after layout.
        public GameObject GetPrefab(StreetBuildingArcadeRole role)
        {
            foreach (var module in Modules)
                if (module != null && module.Enabled && module.Role == role && module.Prefab != null)
                    return module.Prefab;
            return null;
        }

#if UNITY_EDITOR
        internal void MigrateModules()
        {
            if (!_listMigrated && _modules.Count == 0 && HasLegacyPrefabs) _modules = ReadLegacyModules();
            _listMigrated = true;
            _column = _beam = _soffit = _paving = null;
        }
#endif
    }

    /// <summary>
    /// 素材目录与尺寸规格；数量、用途、排列和开关只属于建筑实例。每个条目只引用一个 Prefab；复合几何在 Prefab 内完成。
    /// </summary>
    public sealed class StreetBuildingStyleConfig : ScriptableObject
    {
        [SerializeField, Min(.01f)] private float _cellWidth = 2f;
        [SerializeField] private bool _halfBayParapetCorners;
        [SerializeField, HideInInspector] private float _groundFloorHeight = 4f;
        [SerializeField, HideInInspector] private float _typicalFloorHeight = 3f;
        [SerializeField, HideInInspector] private int _layerSchema;
        [SerializeField] private StreetBuildingGroundLayerConfig _ground = new(4f);
        [SerializeField] private StreetBuildingLayerConfig _upper = new(3f);
        [SerializeField] private StreetBuildingLayerConfig _roof = new(0f);
        [SerializeField, HideInInspector] private bool _arcadeMigrated;
        [SerializeField, HideInInspector] private GameObject _arcadeColumn;
        [SerializeField, HideInInspector] private GameObject _arcadeBeam;
        [SerializeField, HideInInspector] private GameObject _arcadeSoffitPrefab;
        [SerializeField, HideInInspector] private GameObject _arcadePavingPrefab;

        [SerializeField, HideInInspector] private List<StreetBuildingModuleDefinition> _groundFacade = new();
        [SerializeField, HideInInspector] private List<StreetBuildingModuleDefinition> _upperFacade = new();
        [SerializeField, HideInInspector] private List<StreetBuildingModuleDefinition> _sideRear = new();
        [SerializeField, HideInInspector] private List<StreetBuildingModuleDefinition> _convexConcaveCorners = new();
        [SerializeField, HideInInspector] private List<StreetBuildingModuleDefinition> _columnTrimCornice = new();
        [SerializeField, HideInInspector] private List<StreetBuildingModuleDefinition> _roofParapet = new();
        [SerializeField, HideInInspector] private List<StreetBuildingModuleDefinition> _attachments = new();

        public float CellWidth => _cellWidth;
        public bool HalfBayParapetCorners => _halfBayParapetCorners;
        public float GroundFloorHeight => _layerSchema == 0 ? _groundFloorHeight : _ground.Height;
        public float TypicalFloorHeight => _layerSchema == 0 ? _typicalFloorHeight : _upper.Height;
        public StreetBuildingGroundLayerConfig Ground => _ground;
        public StreetBuildingLayerConfig Upper => _upper;
        public StreetBuildingLayerConfig Roof => _roof;
        public bool NeedsLayerMigration => _layerSchema == 0;
        private bool HasLegacyArcadeReferences => !_arcadeMigrated &&
            (_arcadeColumn != null || _arcadeBeam != null || _arcadeSoffitPrefab != null || _arcadePavingPrefab != null);
        public bool NeedsArcadeMigration => _ground.Arcade.HasUnmigratedLegacyPrefabs || HasLegacyArcadeReferences;
        public StreetBuildingArcadeConfig Arcade => HasLegacyArcadeReferences && !_ground.Arcade.HasAuthoredData
            ? new StreetBuildingArcadeConfig(_arcadeColumn, _arcadeBeam, _arcadeSoffitPrefab, _arcadePavingPrefab)
            : _ground.Arcade;
        public GameObject ArcadeColumn => Arcade.GetPrefab(StreetBuildingArcadeRole.Column);
        public GameObject ArcadeBeam => Arcade.GetPrefab(StreetBuildingArcadeRole.Beam);
        public GameObject ArcadeSoffitPrefab => Arcade.GetPrefab(StreetBuildingArcadeRole.Soffit);
        public GameObject ArcadePavingPrefab => Arcade.GetPrefab(StreetBuildingArcadeRole.Paving);

        public IEnumerable<(StreetBuildingModuleGroup Group, StreetBuildingModuleDefinition Module)> EnumerateModules()
        {
            if (_layerSchema > 0)
            {
                foreach (var item in EnumerateLayerModules()) yield return (item.Group, item.Module);
                yield break;
            }
            foreach (StreetBuildingModuleDefinition item in Enumerate(_groundFacade))
                yield return (StreetBuildingModuleGroup.GroundFacade, item);
            foreach (StreetBuildingModuleDefinition item in Enumerate(_upperFacade))
                yield return (StreetBuildingModuleGroup.UpperFacade, item);
            foreach (StreetBuildingModuleDefinition item in Enumerate(_sideRear))
                yield return (StreetBuildingModuleGroup.SideRear, item);
            foreach (StreetBuildingModuleDefinition item in Enumerate(_convexConcaveCorners))
                yield return (StreetBuildingModuleGroup.ConvexConcaveCorner, item);
            foreach (StreetBuildingModuleDefinition item in Enumerate(_columnTrimCornice))
                yield return (StreetBuildingModuleGroup.ColumnTrimCornice, item);
            foreach (StreetBuildingModuleDefinition item in Enumerate(_roofParapet))
                yield return (StreetBuildingModuleGroup.RoofParapet, item);
            foreach (StreetBuildingModuleDefinition item in Enumerate(_attachments))
                yield return (StreetBuildingModuleGroup.Attachments, item);
        }

        private static IEnumerable<StreetBuildingModuleDefinition> Enumerate(
            IEnumerable<StreetBuildingModuleDefinition> source) =>
            source ?? Array.Empty<StreetBuildingModuleDefinition>();

        public IEnumerable<(StreetBuildingFloorMask Floor, StreetBuildingModuleGroup Group,
            StreetBuildingModuleDefinition Module)> EnumerateLayerModules()
        {
            foreach (var pair in new[] { (StreetBuildingFloorMask.Ground, (StreetBuildingLayerConfig)_ground),
                         (StreetBuildingFloorMask.Upper, _upper), (StreetBuildingFloorMask.Roof, _roof) })
                foreach (var item in pair.Item2.Enumerate(pair.Item1))
                    yield return (pair.Item1, item.Group, item.Module);
        }

#if UNITY_EDITOR
        public void SetHalfBayParapetCorners(bool enabled) => _halfBayParapetCorners = enabled;

        // 首层旧分组仅用于兼容读取；迁移保留方向、权重和原始序列化值。
        public bool MigrateGroundWalls() => _ground.MigrateWalls(StreetBuildingModuleRole.GroundWall);
        public bool MigrateUpperWalls() => _upper.MigrateWalls(StreetBuildingModuleRole.MiddleBlank);

        public bool MigrateArcade()
        {
            if (!NeedsArcadeMigration) return false;
            // A configured ground kit owns the complete list, including absent or disabled roles.
            StreetBuildingArcadeConfig arcade = Arcade;
            arcade.MigrateModules();
            _ground.SetArcade(arcade);
            _arcadeColumn = null;
            _arcadeBeam = null;
            _arcadeSoffitPrefab = null;
            _arcadePavingPrefab = null;
            _arcadeMigrated = true;
            return true;
        }

        // Editor-only incremental migration. Build all destination lists before
        // replacing the live data; never duplicate Prefab assets or their GUIDs.
        public bool MigrateLayers()
        {
            if (_layerSchema > 0) return false;
            var ground = new StreetBuildingGroundLayerConfig(_groundFloorHeight);
            ground.SetArcade(_ground.Arcade);
            var upper = new StreetBuildingLayerConfig(_typicalFloorHeight);
            var roof = new StreetBuildingLayerConfig(0f);
            foreach (var item in EnumerateModules())
            {
                var m = item.Module;
                if (m == null || m.Prefab == null || !Enum.IsDefined(typeof(StreetBuildingModuleRole), m.ModuleRole)
                    || m.AllowedFloors == StreetBuildingFloorMask.None || (m.AllowedFloors & ~StreetBuildingFloorMask.All) != 0)
                    throw new InvalidOperationException($"{name}/{item.Group}: invalid legacy module; migration stopped.");
                foreach (var pair in new[] { (StreetBuildingFloorMask.Ground, (StreetBuildingLayerConfig)ground),
                             (StreetBuildingFloorMask.Upper, upper), (StreetBuildingFloorMask.Roof, roof) })
                    if ((m.AllowedFloors & pair.Item1) != 0)
                        pair.Item2.Add(item.Group, m.CopyForFloor(pair.Item1));
            }
            _ground = ground; _upper = upper; _roof = roof; _layerSchema = 1;
            _groundFacade.Clear(); _upperFacade.Clear(); _sideRear.Clear();
            _convexConcaveCorners.Clear(); _columnTrimCornice.Clear(); _roofParapet.Clear(); _attachments.Clear();
            return true;
        }

        public void SetEditorData(float cellWidth, float groundFloorHeight, float typicalFloorHeight,
            IDictionary<StreetBuildingModuleGroup, List<StreetBuildingModuleDefinition>> groups)
        {
            _cellWidth = cellWidth;
            _groundFloorHeight = groundFloorHeight;
            _typicalFloorHeight = typicalFloorHeight;
            _groundFacade = Get(groups, StreetBuildingModuleGroup.GroundFacade);
            _upperFacade = Get(groups, StreetBuildingModuleGroup.UpperFacade);
            _sideRear = Get(groups, StreetBuildingModuleGroup.SideRear);
            _convexConcaveCorners = Get(groups, StreetBuildingModuleGroup.ConvexConcaveCorner);
            _columnTrimCornice = Get(groups, StreetBuildingModuleGroup.ColumnTrimCornice);
            _roofParapet = Get(groups, StreetBuildingModuleGroup.RoofParapet);
            _attachments = Get(groups, StreetBuildingModuleGroup.Attachments);
            _layerSchema = 0;
            MigrateLayers();
        }

        private static List<StreetBuildingModuleDefinition> Get(
            IDictionary<StreetBuildingModuleGroup, List<StreetBuildingModuleDefinition>> groups,
            StreetBuildingModuleGroup key) =>
            groups != null && groups.TryGetValue(key, out List<StreetBuildingModuleDefinition> value)
                ? new List<StreetBuildingModuleDefinition>(value)
                : new List<StreetBuildingModuleDefinition>();
#endif
    }

    [Serializable]
    public sealed class StreetBuildingGroundLayerConfig : StreetBuildingLayerConfig
    {
        [SerializeField] private StreetBuildingArcadeConfig _arcade = new();

        public StreetBuildingGroundLayerConfig(float height) : base(height) { }
        public StreetBuildingArcadeConfig Arcade => _arcade;

#if UNITY_EDITOR
        internal void SetArcade(StreetBuildingArcadeConfig arcade) => _arcade = arcade;
#endif
    }

    [Serializable]
    public class StreetBuildingLayerConfig
    {
        [SerializeField, Min(0)] private float _height;
        [SerializeField] private List<StreetBuildingModuleDefinition> _facade = new();
        [SerializeField] private List<StreetBuildingModuleDefinition> _sideRear = new();
        [SerializeField] private List<StreetBuildingModuleDefinition> _corners = new();
        [SerializeField] private List<StreetBuildingModuleDefinition> _trim = new();
        [SerializeField] private List<StreetBuildingModuleDefinition> _roofSurface = new();
        [SerializeField] private List<StreetBuildingModuleDefinition> _attachments = new();
        public float Height => _height;
        public StreetBuildingLayerConfig(float height) { _height = height; }
        public IEnumerable<(StreetBuildingModuleGroup Group, StreetBuildingModuleDefinition Module)> Enumerate(StreetBuildingFloorMask floor)
        {
            // 分类枚举保持旧数值；楼层归属由调用方的层上下文独立派生。
            foreach (var m in _facade) yield return (m != null && (int)m.ModuleRole <= 3
                ? StreetBuildingModuleGroup.GroundFacade : StreetBuildingModuleGroup.UpperFacade, m);
            foreach (var m in _sideRear) yield return (StreetBuildingModuleGroup.SideRear, m);
            foreach (var m in _corners) yield return (StreetBuildingModuleGroup.ConvexConcaveCorner, m);
            foreach (var m in _trim) yield return (StreetBuildingModuleGroup.ColumnTrimCornice, m);
            foreach (var m in _roofSurface) yield return (StreetBuildingModuleGroup.RoofParapet, m);
            foreach (var m in _attachments) yield return (StreetBuildingModuleGroup.Attachments, m);
        }
#if UNITY_EDITOR
        internal bool MigrateWalls(StreetBuildingModuleRole wallRole)
        {
            if (_sideRear.Count == 0) return false;
            var migrated = new List<StreetBuildingModuleDefinition>(_facade);
            foreach (var source in _sideRear)
            {
                if (source == null || source.ModuleRole is not (StreetBuildingModuleRole.SideWall or StreetBuildingModuleRole.RearWall))
                    throw new InvalidOperationException("旧侧墙分组存在未知用途，无法无损迁移。");
                var copy = JsonUtility.FromJson<StreetBuildingModuleDefinition>(JsonUtility.ToJson(source));
                copy.SetWallRole(wallRole);
                migrated.Add(copy);
            }
            _facade = migrated;
            _sideRear.Clear();
            return true;
        }

        internal void Add(StreetBuildingModuleGroup group, StreetBuildingModuleDefinition module)
        {
            var list = group switch {
                StreetBuildingModuleGroup.GroundFacade or StreetBuildingModuleGroup.UpperFacade => _facade,
                StreetBuildingModuleGroup.SideRear => _sideRear,
                StreetBuildingModuleGroup.ConvexConcaveCorner => _corners,
                StreetBuildingModuleGroup.ColumnTrimCornice => _trim,
                StreetBuildingModuleGroup.RoofParapet => _roofSurface,
                StreetBuildingModuleGroup.Attachments => _attachments,
                _ => throw new ArgumentOutOfRangeException(nameof(group)) };
            list.Add(module);
        }
#endif
    }

    [Serializable]
    public sealed class StreetBuildingModuleAnchor
    {
        [SerializeField] private string _semantic;
        [SerializeField] private Vector3 _position;
        public string Semantic => _semantic;
        public Vector3 Position => _position;
        public StreetBuildingModuleAnchor(string semantic, Vector3 position)
        { _semantic = semantic; _position = position; }
    }

    [Serializable]
    public sealed class StreetBuildingModuleDefinition
    {
        [SerializeField] private GameObject _prefab;
        [SerializeField] private StreetBuildingModuleRole _moduleRole;
        [SerializeField, Min(1)] private int _widthSpan = 1;
        [SerializeField, Min(1)] private int _depthSpan = 1;
        [SerializeField] private StreetBuildingModuleHeightType _heightType = StreetBuildingModuleHeightType.TypicalFloor;
        [SerializeField, Min(0f)] private float _absoluteHeight;
        [SerializeField, Min(.001f)] private float _weight = 1f;
        [SerializeField] private bool _enabled = true;
        [SerializeField] private StreetBuildingFacadeMask _allowedFacades = StreetBuildingFacadeMask.All;
        [SerializeField, HideInInspector] private StreetBuildingFloorMask _allowedFloors = StreetBuildingFloorMask.All;
        [SerializeField] private StreetBuildingAttachmentSubtype _attachmentSubtype;
        [SerializeField, Min(0f)] private float _connectionHeight;
        // 素材局部挂点与连接规格；不包含生成数量、密度或实例布局规则。
        [SerializeField] private bool _hasAttachmentMount;
        [SerializeField] private Vector3 _attachmentMount;
        [SerializeField] private bool _hasConnectionPoints;
        [SerializeField] private Vector3 _connectionStart;
        [SerializeField] private Vector3 _connectionEnd;
        [SerializeField, Min(0f)] private float _connectionRadius;
        [SerializeField] private Vector2 _connectionLengthRange;
        // 扩展点：版本化命名局部锚点；只描述模型几何，不保存生成配额。
        [SerializeField] private List<StreetBuildingModuleAnchor> _style3Anchors = new();

        public GameObject Prefab => _prefab;
        public StreetBuildingModuleRole ModuleRole => _moduleRole;
        public int WidthSpan => Mathf.Max(1, _widthSpan);
        public int DepthSpan => Mathf.Max(1, _depthSpan);
        public StreetBuildingModuleHeightType HeightType => _heightType;
        public float AbsoluteHeight => _absoluteHeight;
        public float Weight => _weight;
        public bool Enabled => _enabled;
        public StreetBuildingFacadeMask AllowedFacades => _allowedFacades;
        public StreetBuildingFloorMask AllowedFloors => _allowedFloors;
        public StreetBuildingAttachmentSubtype AttachmentSubtype => _attachmentSubtype;
        public float ConnectionHeight => _connectionHeight;
        public bool HasAttachmentMount => _hasAttachmentMount;
        public Vector3 AttachmentMount => _attachmentMount;
        public bool HasConnectionPoints => _hasConnectionPoints;
        public Vector3 ConnectionStart => _connectionStart;
        public Vector3 ConnectionEnd => _connectionEnd;
        public float ConnectionRadius => _connectionRadius;
        public Vector2 ConnectionLengthRange => _connectionLengthRange;
        public IReadOnlyList<StreetBuildingModuleAnchor> Style3Anchors =>
            _style3Anchors ?? (IReadOnlyList<StreetBuildingModuleAnchor>)Array.Empty<StreetBuildingModuleAnchor>();

        public float ResolveHeight(StreetBuildingStyleConfig style) => _heightType switch
        {
            StreetBuildingModuleHeightType.GroundFloor => style.GroundFloorHeight,
            StreetBuildingModuleHeightType.TypicalFloor => style.TypicalFloorHeight,
            StreetBuildingModuleHeightType.Absolute => _absoluteHeight,
            _ => 0f,
        };

#if UNITY_EDITOR
        internal void SetWallRole(StreetBuildingModuleRole role) => _moduleRole = role;
        internal StreetBuildingModuleDefinition CopyForFloor(StreetBuildingFloorMask floor)
        {
            var copy = new StreetBuildingModuleDefinition(_prefab, _moduleRole, _widthSpan, _depthSpan,
                _heightType, _absoluteHeight, _weight, _enabled, _allowedFacades, floor,
                _attachmentSubtype, _connectionHeight);
            copy._hasAttachmentMount = _hasAttachmentMount;
            copy._attachmentMount = _attachmentMount;
            copy._hasConnectionPoints = _hasConnectionPoints;
            copy._connectionStart = _connectionStart;
            copy._connectionEnd = _connectionEnd;
            copy._connectionRadius = _connectionRadius;
            copy._connectionLengthRange = _connectionLengthRange;
            copy._style3Anchors = new List<StreetBuildingModuleAnchor>();
            foreach (var anchor in Style3Anchors)
                copy._style3Anchors.Add(new StreetBuildingModuleAnchor(anchor.Semantic, anchor.Position));
            return copy;
        }
        public void SetStyle3Anchor(string semantic, Vector3 position)
        {
            _style3Anchors ??= new();
            int index = _style3Anchors.FindIndex(a => a.Semantic == semantic);
            var anchor = new StreetBuildingModuleAnchor(semantic, position);
            if (index < 0) _style3Anchors.Add(anchor); else _style3Anchors[index] = anchor;
        }
        public void SetAttachmentMount(Vector3 mount)
        { _hasAttachmentMount = true; _attachmentMount = mount; }

        public void SetConnectionGeometry(Vector3 start, Vector3 end, float radius, Vector2 lengthRange)
        {
            _hasConnectionPoints = true;
            _connectionStart = start; _connectionEnd = end;
            _connectionRadius = radius; _connectionLengthRange = lengthRange;
        }
        public StreetBuildingModuleDefinition(GameObject prefab, StreetBuildingModuleRole moduleRole,
            int widthSpan, int depthSpan,
            StreetBuildingModuleHeightType heightType, float absoluteHeight, float weight,
            bool enabled, StreetBuildingFacadeMask allowedFacades,
            StreetBuildingFloorMask allowedFloors,
            StreetBuildingAttachmentSubtype attachmentSubtype = StreetBuildingAttachmentSubtype.Generic,
            float connectionHeight = 0f)
        {
            _prefab = prefab;
            _moduleRole = moduleRole;
            _widthSpan = Mathf.Max(1, widthSpan);
            _depthSpan = Mathf.Max(1, depthSpan);
            _heightType = heightType;
            _absoluteHeight = Mathf.Max(0f, absoluteHeight);
            _weight = weight;
            _enabled = enabled;
            _allowedFacades = allowedFacades;
            _allowedFloors = allowedFloors;
            _attachmentSubtype = attachmentSubtype;
            _connectionHeight = connectionHeight;
        }

#endif
    }
}
