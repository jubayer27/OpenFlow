"use client";

import { useCallback, useEffect, useState } from "react";
import { api, Provider } from "../lib/api";
import {
  ArrowRight, Box, Check, CircleDot, Cloud, Cpu, Database, ExternalLink,
  Globe, Link as LinkIcon, Loader2, Network, RefreshCw, Server, Shield, Sparkles,
  Terminal, Unlink, Wifi, XCircle,
} from "lucide-react";

type ProviderNode = {
  id: string;
  name: string;
  type: "provider";
  synthetic: boolean;
  enabled: boolean;
  health: string;
  credential_status: string;
  base_url?: string;
  models: string[];
  modelConfig?: Provider["model_config"];
};

type ModelNode = {
  id: string;
  name: string;
  type: "model";
  providerId: string;
  providerName: string;
  alias: string;
  tier: string;
  enabled: boolean;
  synthetic: boolean;
  provider_model_id: string;
  context_limit: number;
  output_limit: number;
  input_price: number;
  output_price: number;
};

function useRemote<T>(path: string, interval = 0) {
  const [data, setData] = useState<T | null>(null);
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(true);
  const refresh = useCallback(async () => {
    try { setData(await api<T>(path)); setError(""); }
    catch (error) { setError((error as Error).message); }
    finally { setLoading(false); }
  }, [path]);
  useEffect(() => { setLoading(true); void refresh();
    if (interval) { const timer = setInterval(() => void refresh(), interval); return () => clearInterval(timer); }
  }, [refresh, interval]);
  return { data, error, loading, refresh };
}

function Badge({ children, tone = "" }: { children: React.ReactNode; tone?: string }) {
  return <span className={`badge ${tone}`}>{children}</span>;
}

function StatusDot({ status, label }: { status: string; label?: string }) {
  const isHealthy = status === "available" || status === "stored_encrypted" || status === "not_required";
  const isWarning = status === "not_checked";
  const isError = status === "unavailable" || status === "error" || status === "failed";
  
  return (
    <span className="status-dot" title={label || status}>
      <CircleDot size={8} className={isHealthy ? "healthy" : isWarning ? "warning" : isError ? "error" : ""} />
      <span className="status-label">{status.replace(/_/g, " ")}</span>
    </span>
  );
}

function ProviderCard({ provider, onModelClick }: { provider: ProviderNode; onModelClick: (model: ModelNode) => void }) {
  const isSynthetic = provider.synthetic;
  const isHealthy = provider.health === "available";
  
  return (
    <div className={`provider-card ${isSynthetic ? "synthetic" : ""} ${provider.enabled ? "enabled" : "disabled"}`}>
      <div className="provider-header">
        <div className="provider-icon">
          {isSynthetic ? <Sparkles size={24} /> : provider.base_url?.includes("openrouter") ? <Globe size={24} /> : <Server size={24} />}
        </div>
        <div className="provider-info">
          <h3>{provider.name}</h3>
          <div className="provider-meta">
            <Badge tone={isSynthetic ? "purple" : provider.enabled ? "success" : "danger"}>
              {isSynthetic ? "Synthetic Mock" : provider.enabled ? "Enabled" : "Disabled"}
            </Badge>
            <StatusDot status={provider.health} label="Health" />
            <StatusDot status={provider.credential_status} label="Credentials" />
          </div>
        </div>
        {provider.base_url && (
          <a href={provider.base_url} target="_blank" rel="noopener noreferrer" className="external-link">
            <ExternalLink size={14} />
          </a>
        )}
      </div>
      
      <div className="provider-models">
        {provider.modelConfig?.map((model) => (
          <ModelCard 
            key={model.alias} 
            model={{
              id: `${provider.id}:${model.alias}`,
              name: model.alias,
              type: "model",
              providerId: provider.id,
              providerName: provider.name,
              alias: model.alias,
              tier: model.tier,
              enabled: provider.enabled,
              synthetic: provider.synthetic,
              provider_model_id: model.provider_model_id,
              context_limit: model.context_limit,
              output_limit: model.output_limit,
              input_price: model.input_micro_usd_per_1k,
              output_price: model.output_micro_usd_per_1k,
            }} 
            onClick={onModelClick}
          />
        ))}
        {!provider.modelConfig?.length && provider.models.length > 0 && (
          <div className="model-refs">
            {provider.models.map((id) => (
              <span key={id} className="model-ref-badge">{id}</span>
            ))}
          </div>
        )}
      </div>
    </div>
  );
}

function ModelCard({ model, onClick, isSelected }: { model: ModelNode; onClick: (model: ModelNode) => void; isSelected?: boolean }) {
  const tierColors: Record<string, string> = {
    small: "tier-small",
    medium: "tier-medium",
    large: "tier-large",
  };
  
  return (
    <div 
      className={`model-card ${tierColors[model.tier] || ""} ${model.synthetic ? "synthetic" : ""} ${model.enabled ? "enabled" : "disabled"} ${isSelected ? "selected" : ""}`}
      onClick={() => onClick(model)}
    >
      <div className="model-header">
        <div className="model-icon">
          <Cpu size={16} />
        </div>
        <div className="model-info">
          <strong>{model.alias}</strong>
          <Badge tone="muted" className={tierColors[model.tier] || ""}>{model.tier}</Badge>
        </div>
        <Badge tone={model.enabled ? "success" : "danger"} size="small">
          {model.enabled ? "Active" : "Inactive"}
        </Badge>
      </div>
      <div className="model-details">
        <div className="detail-row">
          <span className="detail-label">Provider ID:</span>
          <span className="detail-value mono">{model.provider_model_id}</span>
        </div>
        <div className="detail-row">
          <span className="detail-label">Context:</span>
          <span className="detail-value">{model.context_limit.toLocaleString()} tokens</span>
        </div>
        <div className="detail-row">
          <span className="detail-label">Output cap:</span>
          <span className="detail-value">{model.output_limit.toLocaleString()} tokens</span>
        </div>
        <div className="detail-row">
          <span className="detail-label">Pricing:</span>
          <span className="detail-value mono">
            ${(model.input_price / 1000).toFixed(6)}/1K in · ${(model.output_price / 1000).toFixed(6)}/1K out
          </span>
        </div>
      </div>
    </div>
  );
}

function ModelDetailPanel({ model, onClose }: { model: ModelNode | null; onClose: () => void }) {
  if (!model) return null;
  
  const tierColors: Record<string, string> = {
    small: "tier-small",
    medium: "tier-medium",
    large: "tier-large",
  };
  
  return (
    <div className="model-detail-panel">
      <div className="panel-header">
        <div className="model-title">
          <div className={`model-icon-large ${tierColors[model.tier] || ""}`}>
            <Cpu size={28} />
          </div>
          <div>
            <h3>{model.alias}</h3>
            <p className="model-subtitle">{model.providerName} · {model.provider_model_id}</p>
          </div>
        </div>
        <button className="icon-button" onClick={onClose} aria-label="Close panel">
          <XCircle size={20} />
        </button>
      </div>
      
      <div className="panel-content">
        <div className="detail-section">
          <h4>Routing Configuration</h4>
          <div className="detail-grid">
            <div className="detail-item">
              <span className="detail-label">Tier</span>
              <Badge tone="muted" className={tierColors[model.tier] || ""}>{model.tier}</Badge>
            </div>
            <div className="detail-item">
              <span className="detail-label">Status</span>
              <Badge tone={model.enabled ? "success" : "danger"}>{model.enabled ? "Enabled" : "Disabled"}</Badge>
            </div>
            <div className="detail-item">
              <span className="detail-label">Type</span>
              <Badge tone={model.synthetic ? "purple" : "warning"}>{model.synthetic ? "Synthetic" : "Live API"}</Badge>
            </div>
          </div>
        </div>
        
        <div className="detail-section">
          <h4>Token Limits</h4>
          <div className="detail-grid">
            <div className="detail-item">
              <span className="detail-label">Context Window</span>
              <strong className="mono">{model.context_limit.toLocaleString()} tokens</strong>
            </div>
            <div className="detail-item">
              <span className="detail-label">Max Output</span>
              <strong className="mono">{model.output_limit.toLocaleString()} tokens</strong>
            </div>
          </div>
        </div>
        
        <div className="detail-section">
          <h4>Pricing (User Supplied, Unverified)</h4>
          <div className="detail-grid">
            <div className="detail-item">
              <span className="detail-label">Input</span>
              <strong className="mono">${(model.input_price / 1000).toFixed(6)} per 1K tokens</strong>
            </div>
            <div className="detail-item">
              <span className="detail-label">Output</span>
              <strong className="mono">${(model.output_price / 1000).toFixed(6)} per 1K tokens</strong>
            </div>
          </div>
          <p className="small-copy">Prices are configured by you and have not been independently verified.</p>
        </div>
        
        <div className="detail-section">
          <h4>Provider Connection</h4>
          <p className="small-copy mono">{model.providerName} (ID: {model.providerId})</p>
        </div>
      </div>
    </div>
  );
}

export default function ProviderGraph() {
  const providers = useRemote<{ providers: Provider[] }>("/v1/providers", 15000);
  const [selectedModel, setSelectedModel] = useState<ModelNode | null>(null);
  
  // Transform provider data into graph nodes
  const providerNodes: ProviderNode[] = providers.data?.providers.map(p => ({
    id: p.id,
    name: p.name,
    type: "provider" as const,
    synthetic: p.synthetic,
    enabled: p.enabled ?? true,
    health: p.health,
    credential_status: p.credential_status,
    base_url: p.base_url,
    models: p.models,
    modelConfig: p.model_config,
  })) || [];
  
  const allModels: ModelNode[] = providerNodes.flatMap(provider => 
    provider.modelConfig?.map(m => ({
      id: `${provider.id}:${m.alias}`,
      name: m.alias,
      type: "model" as const,
      providerId: provider.id,
      providerName: provider.name,
      alias: m.alias,
      tier: m.tier,
      enabled: provider.enabled ?? true,
      synthetic: provider.synthetic,
      provider_model_id: m.provider_model_id,
      context_limit: m.context_limit,
      output_limit: m.output_limit,
      input_price: m.input_micro_usd_per_1k,
      output_price: m.output_micro_usd_per_1k,
    })) || []
  );
  
  const enabledProviders = providerNodes.filter(p => p.enabled).length;
  const totalModels = allModels.length;
  const enabledModels = allModels.filter(m => m.enabled).length;
  const syntheticProviders = providerNodes.filter(p => p.synthetic).length;
  const liveProviders = providerNodes.filter(p => !p.synthetic).length;
  
  const handleModelClick = (model: ModelNode) => {
    setSelectedModel(model);
  };
  
  return (
    <div className="provider-graph">
      <div className="page-heading">
        <div>
          <div className="eyebrow">ORCHESTRATION / PROVIDER GRAPH</div>
          <h1>API Connection Graph</h1>
          <p>Visualize connected providers, their models, and routing configuration.</p>
        </div>
      </div>
      
      {providers.error && <div className="notice error" role="alert">{providers.error}</div>}
      {providers.loading && <div className="loading-state"><Loader2 size={32} className="spin" /><p>Loading provider connections…</p></div>}
      
      <div className="graph-stats">
        <div className="stat-card">
          <span className="stat-icon"><Network size={20} /></span>
          <div><strong>{providerNodes.length}</strong><span>Total Providers</span></div>
        </div>
        <div className="stat-card">
          <span className="stat-icon"><Server size={20} /></span>
          <div><strong>{liveProviders}</strong><span>Live Providers</span></div>
        </div>
        <div className="stat-card">
          <span className="stat-icon"><Sparkles size={20} /></span>
          <div><strong>{syntheticProviders}</strong><span>Synthetic Mock</span></div>
        </div>
        <div className="stat-card">
          <span className="stat-icon"><Cpu size={20} /></span>
          <div><strong>{enabledModels}/{totalModels}</strong><span>Models Enabled</span></div>
        </div>
      </div>
      
      <div className="graph-layout">
        <section className="providers-panel">
          <div className="panel-header">
            <h2>Connected Providers</h2>
            <button className="button secondary" onClick={() => providers.refresh()}>
              <RefreshCw size={14} /> Refresh
            </button>
          </div>
          <div className="providers-list">
            {providerNodes.length === 0 ? (
              <div className="empty-state">
                <Network size={48} />
                <h3>No providers connected</h3>
                <p>Add a provider connection from the Providers page to see it here.</p>
              </div>
            ) : (
              providerNodes.map(provider => (
                <ProviderCard 
                  key={provider.id} 
                  provider={provider} 
                  onModelClick={handleModelClick}
                />
              ))
            )}
          </div>
        </section>
        
        <aside className="models-panel">
          <div className="panel-header">
            <h2>All Models</h2>
            <span className="model-count">{allModels.length} models</span>
          </div>
          <div className="models-list">
            {allModels.length === 0 ? (
              <div className="empty-state small">
                <Cpu size={32} />
                <p>No models configured</p>
              </div>
            ) : (
              allModels.map(model => (
                <ModelCard 
                  key={model.id} 
                  model={model} 
                  onClick={handleModelClick}
                  isSelected={selectedModel?.id === model.id}
                />
              ))
            )}
          </div>
        </aside>
      </div>
      
      <ModelDetailPanel model={selectedModel} onClose={() => setSelectedModel(null)} />
    </div>
  );
}