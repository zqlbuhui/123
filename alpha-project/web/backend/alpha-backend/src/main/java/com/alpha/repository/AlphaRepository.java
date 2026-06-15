package com.alpha.repository;

import com.alpha.model.Alpha;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.jdbc.core.RowMapper;
import org.springframework.stereotype.Repository;

import java.util.List;
import java.util.Map;

/**
 * Alpha 因子数据访问层
 */
@Repository
public class AlphaRepository {

    private final JdbcTemplate jdbc;

    public AlphaRepository(JdbcTemplate jdbc) {
        this.jdbc = jdbc;
    }

    // ── RowMapper ──
    private static final RowMapper<Alpha> ROW_MAPPER = (rs, rowNum) -> {
        Alpha a = new Alpha();
        a.setId(rs.getLong("id"));
        a.setExpression(rs.getString("expression"));
        a.setAlphaId(rs.getString("alpha_id"));
        a.setStage(rs.getString("stage"));
        a.setIsSharpe(rs.getObject("is_sharpe") != null ? rs.getDouble("is_sharpe") : null);
        a.setIsFitness(rs.getObject("is_fitness") != null ? rs.getDouble("is_fitness") : null);
        a.setIsTurnover(rs.getObject("is_turnover") != null ? rs.getDouble("is_turnover") : null);
        a.setIsMargin(rs.getObject("is_margin") != null ? rs.getDouble("is_margin") : null);
        a.setOsSharpe(rs.getObject("os_sharpe") != null ? rs.getDouble("os_sharpe") : null);
        a.setOsFitness(rs.getObject("os_fitness") != null ? rs.getDouble("os_fitness") : null);
        a.setUniverse(rs.getString("universe"));
        a.setNeutralization(rs.getString("neutralization"));
        a.setDecay(rs.getObject("decay") != null ? rs.getInt("decay") : null);
        a.setDelay(rs.getObject("delay") != null ? rs.getInt("delay") : null);
        a.setTruncation(rs.getObject("truncation") != null ? rs.getDouble("truncation") : null);
        a.setField1(rs.getString("field1"));
        a.setField2(rs.getString("field2"));
        a.setField3(rs.getString("field3"));
        a.setTemplate(rs.getString("template"));
        a.setDatasetType(rs.getString("dataset_type"));
        a.setFingerprint(rs.getString("fingerprint"));
        a.setAttributionJson(rs.getString("attribution_json"));
        a.setCreatedAt(rs.getString("created_at"));
        a.setUpdatedAt(rs.getString("updated_at"));
        return a;
    };

    // ── 基础查询 ──

    public long count() {
        return jdbc.queryForObject("SELECT COUNT(*) FROM alphas", Long.class);
    }

    public Alpha findById(long id) {
        List<Alpha> list = jdbc.query("SELECT * FROM alphas WHERE id = ?", ROW_MAPPER, id);
        return list.isEmpty() ? null : list.get(0);
    }

    /**
     * 分页查询（支持筛选 + 排序）
     */
    public List<Alpha> findPaged(String stage, String universe, String neutralization,
                                  String datasetType, String search,
                                  String sort, String order, int limit, int offset) {
        StringBuilder sql = new StringBuilder("SELECT * FROM alphas WHERE 1=1");
        List<Object> params = new java.util.ArrayList<>();

        if (stage != null && !stage.isEmpty()) {
            sql.append(" AND stage = ?"); params.add(stage);
        }
        if (universe != null && !universe.isEmpty()) {
            sql.append(" AND universe = ?"); params.add(universe);
        }
        if (neutralization != null && !neutralization.isEmpty()) {
            sql.append(" AND neutralization = ?"); params.add(neutralization);
        }
        if (datasetType != null && !datasetType.isEmpty()) {
            sql.append(" AND dataset_type = ?"); params.add(datasetType);
        }
        if (search != null && !search.isEmpty()) {
            sql.append(" AND expression LIKE ?"); params.add("%" + search + "%");
        }

        sql.append(" ORDER BY ").append(sort).append(" ").append(order);
        sql.append(" LIMIT ? OFFSET ?");
        params.add(limit);
        params.add(offset);

        return jdbc.query(sql.toString(), ROW_MAPPER, params.toArray());
    }

    /**
     * 计数（带筛选）
     */
    public long countFiltered(String stage, String universe, String neutralization,
                               String datasetType, String search) {
        StringBuilder sql = new StringBuilder("SELECT COUNT(*) FROM alphas WHERE 1=1");
        List<Object> params = new java.util.ArrayList<>();

        if (stage != null && !stage.isEmpty()) {
            sql.append(" AND stage = ?"); params.add(stage);
        }
        if (universe != null && !universe.isEmpty()) {
            sql.append(" AND universe = ?"); params.add(universe);
        }
        if (neutralization != null && !neutralization.isEmpty()) {
            sql.append(" AND neutralization = ?"); params.add(neutralization);
        }
        if (datasetType != null && !datasetType.isEmpty()) {
            sql.append(" AND dataset_type = ?"); params.add(datasetType);
        }
        if (search != null && !search.isEmpty()) {
            sql.append(" AND expression LIKE ?"); params.add("%" + search + "%");
        }

        return jdbc.queryForObject(sql.toString(), Long.class, params.toArray());
    }

    // ── 统计查询 ──

    public Double avgSharpe() {
        return jdbc.queryForObject(
                "SELECT AVG(is_sharpe) FROM alphas WHERE is_sharpe IS NOT NULL", Double.class);
    }

    public Double maxSharpe() {
        return jdbc.queryForObject("SELECT MAX(is_sharpe) FROM alphas", Double.class);
    }

    public Double avgFitness() {
        return jdbc.queryForObject(
                "SELECT AVG(is_fitness) FROM alphas WHERE is_fitness IS NOT NULL", Double.class);
    }

    public long distinctFieldCount() {
        return jdbc.queryForObject(
                "SELECT COUNT(DISTINCT field1) FROM alphas WHERE field1 IS NOT NULL", Long.class);
    }

    public List<Map<String, Object>> recentAlphas(int limit) {
        return jdbc.queryForList("SELECT * FROM alphas ORDER BY created_at DESC LIMIT ?", limit);
    }

    /**
     * Sharpe 分布（直方图，0.25 步长）
     */
    public List<Map<String, Object>> sharpeDistribution() {
        return jdbc.queryForList("""
            SELECT ROUND(is_sharpe * 4) / 4.0 AS bucket, COUNT(*) AS cnt
            FROM alphas WHERE is_sharpe IS NOT NULL
            GROUP BY bucket ORDER BY bucket
        """);
    }

    /**
     * 阶段分布
     */
    public List<Map<String, Object>> stageDistribution() {
        return jdbc.queryForList("""
            SELECT stage, COUNT(*) AS cnt FROM alphas
            WHERE stage IS NOT NULL GROUP BY stage ORDER BY cnt DESC
        """);
    }

    /**
     * Universe 分布
     */
    public List<Map<String, Object>> universeDistribution() {
        return jdbc.queryForList("""
            SELECT universe, COUNT(*) AS cnt FROM alphas
            WHERE universe IS NOT NULL GROUP BY universe ORDER BY cnt DESC
        """);
    }

    /**
     * 字段对统计
     */
    public List<Map<String, Object>> fieldPairs(int limit) {
        return jdbc.queryForList("""
            SELECT field1, field2, COUNT(*) AS cnt,
                   AVG(is_sharpe) AS avg_sharpe, MAX(is_sharpe) AS max_sharpe
            FROM alphas WHERE field1 IS NOT NULL
            GROUP BY field1, field2 ORDER BY cnt DESC LIMIT ?
        """, limit);
    }

    /**
     * Sharpe vs Fitness 散点
     */
    public List<Map<String, Object>> sharpeVsFitness() {
        return jdbc.queryForList("""
            SELECT is_sharpe, is_fitness, stage FROM alphas
            WHERE is_sharpe IS NOT NULL AND is_fitness IS NOT NULL
        """);
    }

    /**
     * Sharpe vs Turnover 散点
     */
    public List<Map<String, Object>> sharpeVsTurnover() {
        return jdbc.queryForList("""
            SELECT is_sharpe, is_turnover, stage FROM alphas
            WHERE is_sharpe IS NOT NULL AND is_turnover IS NOT NULL
        """);
    }

    /**
     * 字段使用统计
     */
    public List<Map<String, Object>> fieldUsage(int limit) {
        return jdbc.queryForList("""
            SELECT field1 AS field, COUNT(*) AS cnt,
                   AVG(is_sharpe) AS avg_sharpe
            FROM alphas WHERE field1 IS NOT NULL
            GROUP BY field1 ORDER BY cnt DESC LIMIT ?
        """, limit);
    }

    /**
     * 中性化分布
     */
    public List<Map<String, Object>> neutralizationDistribution() {
        return jdbc.queryForList("""
            SELECT neutralization, COUNT(*) AS cnt FROM alphas
            WHERE neutralization IS NOT NULL
            GROUP BY neutralization ORDER BY cnt DESC
        """);
    }

    /**
     * 信号类型分布（从 attribution_json 解析）
     */
    public List<Map<String, Object>> signalTypes() {
        return jdbc.queryForList("""
            SELECT
                COALESCE(
                    json_extract(attribution_json, '$.signal_type'),
                    'unknown'
                ) AS signal_type,
                COUNT(*) AS cnt
            FROM alphas
            WHERE attribution_json IS NOT NULL
            GROUP BY signal_type
            ORDER BY cnt DESC
        """);
    }

    /**
     * 衰减状态分布
     */
    public List<Map<String, Object>> decayRegimes() {
        return jdbc.queryForList("""
            SELECT
                COALESCE(
                    json_extract(attribution_json, '$.decay_regime'),
                    'unknown'
                ) AS decay_regime,
                COUNT(*) AS cnt
            FROM alphas
            WHERE attribution_json IS NOT NULL
            GROUP BY decay_regime
            ORDER BY cnt DESC
        """);
    }
}
