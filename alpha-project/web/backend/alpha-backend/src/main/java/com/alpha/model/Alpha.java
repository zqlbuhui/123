package com.alpha.model;

import com.fasterxml.jackson.annotation.JsonInclude;

/**
 * Alpha 因子实体
 */
@JsonInclude(JsonInclude.Include.NON_NULL)
public class Alpha {
    private Long id;
    private String expression;
    private String alphaId;
    private String stage;
    private Double isSharpe;
    private Double isFitness;
    private Double isTurnover;
    private Double isMargin;
    private Double osSharpe;
    private Double osFitness;
    private String universe;
    private String neutralization;
    private Integer decay;
    private Integer delay;
    private Double truncation;
    private String field1;
    private String field2;
    private String field3;
    private String template;
    private String datasetType;
    private String fingerprint;
    private String attributionJson;
    private String createdAt;
    private String updatedAt;

    // ── Getters & Setters ──

    public Long getId() { return id; }
    public void setId(Long id) { this.id = id; }

    public String getExpression() { return expression; }
    public void setExpression(String expression) { this.expression = expression; }

    public String getAlphaId() { return alphaId; }
    public void setAlphaId(String alphaId) { this.alphaId = alphaId; }

    public String getStage() { return stage; }
    public void setStage(String stage) { this.stage = stage; }

    public Double getIsSharpe() { return isSharpe; }
    public void setIsSharpe(Double isSharpe) { this.isSharpe = isSharpe; }

    public Double getIsFitness() { return isFitness; }
    public void setIsFitness(Double isFitness) { this.isFitness = isFitness; }

    public Double getIsTurnover() { return isTurnover; }
    public void setIsTurnover(Double isTurnover) { this.isTurnover = isTurnover; }

    public Double getIsMargin() { return isMargin; }
    public void setIsMargin(Double isMargin) { this.isMargin = isMargin; }

    public Double getOsSharpe() { return osSharpe; }
    public void setOsSharpe(Double osSharpe) { this.osSharpe = osSharpe; }

    public Double getOsFitness() { return osFitness; }
    public void setOsFitness(Double osFitness) { this.osFitness = osFitness; }

    public String getUniverse() { return universe; }
    public void setUniverse(String universe) { this.universe = universe; }

    public String getNeutralization() { return neutralization; }
    public void setNeutralization(String neutralization) { this.neutralization = neutralization; }

    public Integer getDecay() { return decay; }
    public void setDecay(Integer decay) { this.decay = decay; }

    public Integer getDelay() { return delay; }
    public void setDelay(Integer delay) { this.delay = delay; }

    public Double getTruncation() { return truncation; }
    public void setTruncation(Double truncation) { this.truncation = truncation; }

    public String getField1() { return field1; }
    public void setField1(String field1) { this.field1 = field1; }

    public String getField2() { return field2; }
    public void setField2(String field2) { this.field2 = field2; }

    public String getField3() { return field3; }
    public void setField3(String field3) { this.field3 = field3; }

    public String getTemplate() { return template; }
    public void setTemplate(String template) { this.template = template; }

    public String getDatasetType() { return datasetType; }
    public void setDatasetType(String datasetType) { this.datasetType = datasetType; }

    public String getFingerprint() { return fingerprint; }
    public void setFingerprint(String fingerprint) { this.fingerprint = fingerprint; }

    public String getAttributionJson() { return attributionJson; }
    public void setAttributionJson(String attributionJson) { this.attributionJson = attributionJson; }

    public String getCreatedAt() { return createdAt; }
    public void setCreatedAt(String createdAt) { this.createdAt = createdAt; }

    public String getUpdatedAt() { return updatedAt; }
    public void setUpdatedAt(String updatedAt) { this.updatedAt = updatedAt; }
}
