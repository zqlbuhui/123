package com.alpha.controller;

import com.alpha.service.AlphaService;
import org.springframework.web.bind.annotation.*;

import java.util.List;
import java.util.Map;

/**
 * 统计数据 API（供 Chart.js 前端调用）
 */
@RestController
@RequestMapping("/api")
public class StatsController {

    private final AlphaService service;

    public StatsController(AlphaService service) {
        this.service = service;
    }

    @GetMapping("/stats")
    public Map<String, Object> stats() {
        return service.getStats();
    }

    @GetMapping("/sharpe-distribution")
    public Map<String, Object> sharpeDistribution() {
        return service.getSharpeDistribution();
    }

    @GetMapping("/stage-distribution")
    public Map<String, Object> stageDistribution() {
        return service.getStageDistribution();
    }

    @GetMapping("/universe-distribution")
    public Map<String, Object> universeDistribution() {
        return service.getUniverseDistribution();
    }

    @GetMapping("/field-pairs")
    public List<Map<String, Object>> fieldPairs(
            @RequestParam(defaultValue = "20") int limit) {
        return service.getFieldPairs(limit);
    }

    @GetMapping("/sharpe-vs-fitness")
    public List<Map<String, Object>> sharpeVsFitness() {
        return service.getSharpeVsFitness();
    }

    @GetMapping("/sharpe-vs-turnover")
    public List<Map<String, Object>> sharpeVsTurnover() {
        return service.getSharpeVsTurnover();
    }

    @GetMapping("/signal-types")
    public Map<String, Object> signalTypes() {
        return service.getSignalTypes();
    }

    @GetMapping("/decay-regimes")
    public Map<String, Object> decayRegimes() {
        return service.getDecayRegimes();
    }

    @GetMapping("/field-usage")
    public List<Map<String, Object>> fieldUsage(
            @RequestParam(defaultValue = "20") int limit) {
        return service.getFieldUsage(limit);
    }

    @GetMapping("/neutralization-distribution")
    public Map<String, Object> neutralizationDistribution() {
        return service.getNeutralizationDistribution();
    }
}
