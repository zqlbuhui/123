package com.alpha.controller;

import com.alpha.model.Alpha;
import com.alpha.service.AlphaService;
import org.springframework.http.ResponseEntity;
import org.springframework.web.bind.annotation.*;

import java.util.List;
import java.util.Map;

/**
 * Alpha 因子 CRUD + 筛选
 */
@RestController
@RequestMapping("/api")
public class AlphaController {

    private final AlphaService service;

    public AlphaController(AlphaService service) {
        this.service = service;
    }

    /**
     * GET /api/alphas — 分页列表
     */
    @GetMapping("/alphas")
    public ResponseEntity<Map<String, Object>> getAlphas(
            @RequestParam(defaultValue = "1") int page,
            @RequestParam(defaultValue = "20") int perPage,
            @RequestParam(required = false) String stage,
            @RequestParam(required = false) String universe,
            @RequestParam(required = false) String neutralization,
            @RequestParam(required = false) String datasetType,
            @RequestParam(required = false) String search,
            @RequestParam(defaultValue = "is_sharpe") String sort,
            @RequestParam(defaultValue = "desc") String order) {

        return ResponseEntity.ok(service.getAlphas(
                stage, universe, neutralization, datasetType, search,
                sort, order, page, perPage));
    }

    /**
     * GET /api/alphas/{id} — 详情
     */
    @GetMapping("/alphas/{id}")
    public ResponseEntity<Alpha> getAlphaById(@PathVariable long id) {
        Alpha alpha = service.getAlphaById(id);
        if (alpha == null) {
            return ResponseEntity.notFound().build();
        }
        return ResponseEntity.ok(alpha);
    }

    /**
     * GET /api/recent — 最近 N 条
     */
    @GetMapping("/recent")
    public ResponseEntity<List<Map<String, Object>>> recentAlphas(
            @RequestParam(defaultValue = "10") int limit) {
        return ResponseEntity.ok(service.recentAlphas(limit));
    }
}
