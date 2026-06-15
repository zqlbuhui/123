package com.alpha.service;

import com.alpha.model.Alpha;
import com.alpha.repository.AlphaRepository;
import org.springframework.stereotype.Service;

import java.util.*;

/**
 * Alpha 因子业务逻辑层
 */
@Service
public class AlphaService {

    private static final Set<String> ALLOWED_SORT = Set.of(
            "is_sharpe", "is_fitness", "is_turnover", "is_margin",
            "os_sharpe", "os_fitness", "created_at", "id"
    );

    private final AlphaRepository repo;

    public AlphaService(AlphaRepository repo) {
        this.repo = repo;
    }

    // ── 仪表盘统计 ──

    public Map<String, Object> getStats() {
        Map<String, Object> stats = new LinkedHashMap<>();
        stats.put("total", repo.count());
        Double avgSharpe = repo.avgSharpe();
        stats.put("avg_sharpe", avgSharpe != null ? Math.round(avgSharpe * 10000.0) / 10000.0 : 0);
        Double maxSharpe = repo.maxSharpe();
        stats.put("max_sharpe", maxSharpe != null ? Math.round(maxSharpe * 10000.0) / 10000.0 : 0);
        Double avgFitness = repo.avgFitness();
        stats.put("avg_fitness", avgFitness != null ? Math.round(avgFitness * 10000.0) / 10000.0 : 0);
        stats.put("field_count", repo.distinctFieldCount());
        return stats;
    }

    public List<Map<String, Object>> recentAlphas(int limit) {
        return repo.recentAlphas(limit);
    }

    // ── Alpha 列表 ──

    /**
     * 分页查询 Alpha 因子
     */
    public Map<String, Object> getAlphas(String stage, String universe, String neutralization,
                                          String datasetType, String search,
                                          String sort, String order, int page, int perPage) {
        // 参数校验
        if (!ALLOWED_SORT.contains(sort)) sort = "is_sharpe";
        if (!"asc".equalsIgnoreCase(order) && !"desc".equalsIgnoreCase(order)) order = "desc";

        long total = repo.countFiltered(stage, universe, neutralization, datasetType, search);
        int totalPages = Math.max((int) Math.ceil((double) total / perPage), 1);
        page = Math.max(1, Math.min(page, totalPages));
        int offset = (page - 1) * perPage;

        List<Alpha> alphas = repo.findPaged(stage, universe, neutralization, datasetType, search,
                sort, order, perPage, offset);

        Map<String, Object> result = new LinkedHashMap<>();
        result.put("data", alphas);
        result.put("page", page);
        result.put("total_pages", totalPages);
        result.put("total", total);
        result.put("sort", sort);
        result.put("order", order.toLowerCase());
        return result;
    }

    /**
     * Alpha 详情
     */
    public Alpha getAlphaById(long id) {
        return repo.findById(id);
    }

    // ── 分布统计 ──

    public Map<String, Object> getSharpeDistribution() {
        List<Map<String, Object>> rows = repo.sharpeDistribution();
        List<String> labels = new ArrayList<>();
        List<Long> data = new ArrayList<>();
        for (Map<String, Object> row : rows) {
            labels.add(String.format("%.2f", ((Number) row.get("bucket")).doubleValue()));
            data.add(((Number) row.get("cnt")).longValue());
        }
        return Map.of("labels", labels, "data", data);
    }

    public Map<String, Object> getStageDistribution() {
        return toLabelData(repo.stageDistribution(), "stage", "cnt");
    }

    public Map<String, Object> getUniverseDistribution() {
        return toLabelData(repo.universeDistribution(), "universe", "cnt");
    }

    public List<Map<String, Object>> getFieldPairs(int limit) {
        return repo.fieldPairs(limit);
    }

    public List<Map<String, Object>> getSharpeVsFitness() {
        return repo.sharpeVsFitness();
    }

    public List<Map<String, Object>> getSharpeVsTurnover() {
        return repo.sharpeVsTurnover();
    }

    public Map<String, Object> getSignalTypes() {
        return toLabelData(repo.signalTypes(), "signal_type", "cnt");
    }

    public Map<String, Object> getDecayRegimes() {
        return toLabelData(repo.decayRegimes(), "decay_regime", "cnt");
    }

    public List<Map<String, Object>> getFieldUsage(int limit) {
        return repo.fieldUsage(limit);
    }

    public Map<String, Object> getNeutralizationDistribution() {
        return toLabelData(repo.neutralizationDistribution(), "neutralization", "cnt");
    }

    // ── 工具方法 ──

    private Map<String, Object> toLabelData(List<Map<String, Object>> rows,
                                             String labelKey, String dataKey) {
        List<String> labels = new ArrayList<>();
        List<Long> data = new ArrayList<>();
        for (Map<String, Object> row : rows) {
            labels.add(String.valueOf(row.get(labelKey)));
            data.add(((Number) row.get(dataKey)).longValue());
        }
        return Map.of("labels", labels, "data", data);
    }
}
